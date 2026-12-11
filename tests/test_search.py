from datetime import date

import pytest
from django.http import QueryDict

from double_bill.catalogue.search import (
    PAGE_SIZE,
    Filters,
    build_queryset,
    genre_choices,
    parse_filters,
    search_films,
    year_bounds,
)
from double_bill.ingest.load import store_film
from double_bill.ingest.parse import parse_film
from tests.builders import cast_credit, crew_credit, make_payload

pytestmark = pytest.mark.django_db

DRAMA = {"id": 18, "name": "Drama"}
COMEDY = {"id": 35, "name": "Comedy"}
WESTERN = {"id": 37, "name": "Western"}


def add(tmdb_id, title, **overrides):
    """Store a small film. Genres, cast and crew can be passed as overrides."""
    payload = make_payload(id=tmdb_id, title=title, **overrides)
    return store_film(parse_film(payload))


def ids(filters: Filters) -> list[int]:
    return [film.tmdb_id for film in build_queryset(filters)]


def named(person_id, name, order=0, cast_id=None):
    return {**cast_credit(person_id, order, cast_id), "name": name}


def director(person_id, name):
    return {**crew_credit(person_id, "Director"), "name": name}


class TestTextSearch:
    def setup_method(self):
        add(
            1,
            "The Matrix",
            original_title="The Matrix",
            credits={
                "cast": [named(10, "Keanu Reeves", 0, "matrix-cast")],
                "crew": [director(20, "Lana Wachowski")],
            },
            keywords={"keywords": [{"id": 5, "name": "dystopia"}]},
            alternative_titles={
                "titles": [{"title": "Matrix", "iso_3166_1": "DE", "type": ""}]
            },
        )
        add(
            2,
            "Speed",
            credits={"cast": [named(10, "Keanu Reeves", 0, "speed-cast")], "crew": []},
        )
        add(
            3,
            "Spirited Away",
            original_title="千と千尋の神隠し",
            alternative_titles={
                "titles": [{"title": "Chihiros Reise", "iso_3166_1": "DE", "type": ""}]
            },
        )

    def test_matches_a_title(self):
        assert ids(Filters(q="matrix")) == [1]

    def test_is_not_case_sensitive_and_matches_part_of_a_word(self):
        assert ids(Filters(q="SPIRIT")) == [3]

    def test_matches_an_actor(self):
        assert sorted(ids(Filters(q="keanu"))) == [1, 2]

    def test_matches_a_director(self):
        assert ids(Filters(q="wachowski")) == [1]

    def test_matches_a_keyword(self):
        assert ids(Filters(q="dystopia")) == [1]

    def test_matches_an_alternative_title(self):
        assert ids(Filters(q="chihiros")) == [3]

    def test_matches_the_original_title(self):
        assert ids(Filters(q="千と千尋")) == [3]

    def test_every_word_must_match_somewhere(self):
        assert ids(Filters(q="keanu matrix")) == [1]
        assert ids(Filters(q="keanu spirited")) == []

    def test_a_film_matching_in_several_places_appears_once(self):
        assert ids(Filters(q="matrix")).count(1) == 1

    def test_no_match_gives_nothing(self):
        assert ids(Filters(q="zzzzz")) == []

    def test_an_empty_search_returns_everything(self):
        assert sorted(ids(Filters())) == [1, 2, 3]


class TestGenres:
    def setup_method(self):
        add(1, "A", genres=[DRAMA])
        add(2, "B", genres=[DRAMA, COMEDY])
        add(3, "C", genres=[COMEDY, WESTERN])

    def test_one_genre(self):
        assert sorted(ids(Filters(genres=(18,)))) == [1, 2]

    def test_several_genres_must_all_match(self):
        assert ids(Filters(genres=(18, 35))) == [2]

    def test_no_film_appears_twice(self):
        assert sorted(ids(Filters(genres=(35,)))) == [2, 3]

    def test_the_genre_list_only_has_genres_in_use(self):
        from double_bill.catalogue.models import Genre

        Genre.objects.create(id=99, name="Unused")

        assert [g.name for g in genre_choices()] == ["Comedy", "Drama", "Western"]


class TestYears:
    def setup_method(self):
        add(1, "Old", release_date="1950-06-01")
        add(2, "Middle", release_date="1990-01-01")
        add(3, "New", release_date="2020-12-31")
        add(4, "Undated", release_date="")

    def test_bounds_come_from_the_data(self):
        assert year_bounds() == (1950, 2020)

    def test_a_range_is_inclusive_at_both_ends(self):
        assert sorted(ids(Filters(year_min=1990, year_max=2020))) == [2, 3]
        assert ids(Filters(year_min=1950, year_max=1990)) == [1, 2]

    def test_a_single_year(self):
        assert ids(Filters(year_min=1990, year_max=1990)) == [2]

    def test_the_full_range_keeps_undated_films(self):
        assert sorted(ids(Filters(year_min=1950, year_max=2020))) == [1, 2, 3, 4]

    def test_a_narrowed_range_drops_undated_films(self):
        assert 4 not in ids(Filters(year_min=1951, year_max=2020))
        assert 4 not in ids(Filters(year_min=1950, year_max=2019))


class TestRating:
    def setup_method(self):
        add(1, "Loved", vote_average=8.5, vote_count=500)
        add(2, "Fine", vote_average=6.0, vote_count=500)
        add(3, "Few votes", vote_average=10.0, vote_count=2)

    def test_minimum_rating(self):
        assert ids(Filters(min_rating=7.0)) == [1]

    def test_a_perfect_score_from_a_few_votes_does_not_count(self):
        assert 3 not in ids(Filters(min_rating=1.0))

    def test_no_minimum_keeps_everything(self):
        assert sorted(ids(Filters())) == [1, 2, 3]


class TestSorting:
    def setup_method(self):
        add(1, "Banana", popularity=5.0, vote_average=7.0, vote_count=50,
            release_date="1990-01-01")
        add(2, "Apple", popularity=9.0, vote_average=9.0, vote_count=50,
            release_date="2010-01-01")
        add(3, "Cherry", popularity=1.0, vote_average=5.0, vote_count=50,
            release_date="1970-01-01")

    def test_popularity_is_the_default(self):
        assert ids(Filters()) == [2, 1, 3]

    def test_rating(self):
        assert ids(Filters(sort="rating")) == [2, 1, 3]

    def test_newest_and_oldest(self):
        assert ids(Filters(sort="newest")) == [2, 1, 3]
        assert ids(Filters(sort="oldest")) == [3, 1, 2]

    def test_title(self):
        assert ids(Filters(sort="title")) == [2, 1, 3]

    def test_films_with_no_value_sort_last(self):
        add(4, "No data", popularity=None, release_date="")

        assert ids(Filters())[-1] == 4
        assert ids(Filters(sort="oldest"))[-1] == 4


class TestPaging:
    def setup_method(self):
        for i in range(1, PAGE_SIZE + 7):
            add(i, f"Film {i:02d}", popularity=float(1000 - i))

    def test_a_page_holds_the_page_size(self):
        page = search_films(Filters())

        assert len(page.object_list) == PAGE_SIZE
        assert page.paginator.count == PAGE_SIZE + 6
        assert page.paginator.num_pages == 2

    def test_the_second_page_has_the_rest(self):
        page = search_films(Filters(page=2))

        assert len(page.object_list) == 6
        assert not page.has_next()

    def test_a_page_past_the_end_gives_the_last_page(self):
        assert search_films(Filters(page=99)).number == 2

    def test_pages_do_not_overlap(self):
        first = {f.tmdb_id for f in search_films(Filters(page=1)).object_list}
        second = {f.tmdb_id for f in search_films(Filters(page=2)).object_list}

        assert not first & second


class TestCardData:
    def test_the_directors_and_cast_come_with_the_page(self, django_assert_num_queries):
        add(
            1,
            "Film",
            credits={
                "cast": [named(10, "Actor One"), named(11, "Actor Two", 1)],
                "crew": [director(20, "The Director")],
            },
            genres=[DRAMA],
        )
        films = list(search_films(Filters()).object_list)

        with django_assert_num_queries(0):
            film = films[0]
            assert [d.person.name for d in film.directors] == ["The Director"]
            assert [c.person.name for c in film.cast.all()] == [
                "Actor One",
                "Actor Two",
            ]
            assert [g.name for g in film.genres.all()] == ["Drama"]


class TestParseFilters:
    def parse(self, query: str) -> Filters:
        return parse_filters(QueryDict(query))

    def test_reads_every_filter(self):
        filters = self.parse(
            "q=matrix&genre=18&genre=35&year_min=1990&year_max=2000"
            "&min_rating=7.5&sort=rating&page=3"
        )

        assert filters == Filters("matrix", (18, 35), 1990, 2000, 7.5, "rating", 3)

    def test_an_empty_query_gives_the_defaults(self):
        assert self.parse("") == Filters()

    def test_nonsense_values_are_ignored(self):
        filters = self.parse(
            "genre=abc&genre=&year_min=x&year_max=&min_rating=lots&sort=evil&page=-4"
        )

        assert filters == Filters()

    def test_rating_is_kept_between_zero_and_ten(self):
        assert self.parse("min_rating=99").min_rating == 10.0
        assert self.parse("min_rating=-3").min_rating == 0.0

    def test_the_search_text_is_trimmed_and_limited(self):
        assert self.parse("q=%20%20matrix%20%20").q == "matrix"
        assert len(self.parse("q=" + "a" * 500).q) == 100


class TestViews:
    def setup_method(self):
        add(
            1,
            "The Matrix",
            release_date="1999-03-31",
            genres=[DRAMA],
            popularity=9.0,
            credits={
                "cast": [named(10, "Keanu Reeves", 0, "c1")],
                "crew": [director(20, "Lana Wachowski")],
            },
        )
        add(
            2,
            "Other Film",
            release_date="2001-01-01",
            popularity=1.0,
            genres=[COMEDY],
        )

    def test_the_search_page_lists_films(self, client):
        response = client.get("/")

        assert response.status_code == 200
        body = response.content.decode()
        assert "The Matrix" in body and "Other Film" in body
        assert "<html" in body
        assert "Keanu Reeves" in body
        assert "2 films" in body

    def test_searching_narrows_the_results(self, client):
        body = client.get("/", {"q": "keanu"}).content.decode()

        assert "The Matrix" in body
        assert "Other Film" not in body
        assert "1 film" in body

    def test_the_genre_tags_and_year_range_are_on_the_page(self, client):
        body = client.get("/", {"genre": "18"}).content.decode()

        assert 'name="genre" value="18"' in body
        assert "checked" in body
        assert 'name="year_min"' in body and 'min="1999"' in body
        assert "Other Film" not in body

    def test_the_partial_is_only_the_results(self, client):
        body = client.get("/", {"q": "matrix", "partial": "1"}).content.decode()

        assert "<html" not in body
        assert "The Matrix" in body

    def test_an_empty_result_says_so(self, client):
        body = client.get("/", {"q": "zzzz"}).content.decode()

        assert "No films match" in body

    def test_bad_input_does_not_break_the_page(self, client):
        response = client.get("/", {"year_min": "abc", "genre": "x", "page": "-1"})

        assert response.status_code == 200

    def test_a_film_page(self, client):
        body = client.get("/film/1/").content.decode()

        assert "The Matrix" in body
        assert "Keanu Reeves" in body
        assert "Lana Wachowski" in body

    def test_an_unknown_film_is_a_404(self, client):
        assert client.get("/film/999/").status_code == 404

    def test_a_film_page_shows_oscars(self, client):
        from double_bill.catalogue.models import OscarNomination

        OscarNomination.objects.create(
            film_id=1,
            category="best_cinematography",
            ceremony_year=2000,
            won=True,
            nominee="Bill Pope",
        )

        body = client.get("/film/1/").content.decode()

        assert "Best Cinematography" in body and "Bill Pope" in body
        assert "Won" in body

    def test_page_links_keep_the_filters(self, client):
        for i in range(10, 10 + PAGE_SIZE):
            add(i, f"Drama {i}", genres=[DRAMA], popularity=0.5)

        body = client.get("/", {"genre": "18"}).content.decode()

        assert "genre=18&page=2" in body

    def test_the_page_uses_a_stylesheet_and_no_inline_css(self, client):
        for url in ("/", "/film/1/"):
            body = client.get(url).content.decode()

            assert (
                '<link rel="stylesheet" href="/static/catalogue/css/styles.css">'
                in body
            )
            assert "<style" not in body
            assert "style=" not in body

    def test_the_tmdb_attribution_is_shown(self, client):
        assert "not endorsed or certified by TMDB" in client.get("/").content.decode()


class TestEnglishOnly:
    def setup_method(self):
        add(1, "English film", original_language="en")
        add(2, "Film français", original_language="fr")
        add(3, "Japanese film", original_language="ja")
        add(4, "No language recorded", original_language="")

    def test_off_by_default_keeps_every_language(self):
        assert sorted(ids(Filters())) == [1, 2, 3, 4]

    def test_only_films_made_in_english(self):
        assert ids(Filters(english_only=True)) == [1]

    def test_combines_with_the_other_filters(self):
        add(5, "English comedy", original_language="en", genres=[COMEDY])
        add(6, "French comedy", original_language="fr", genres=[COMEDY])

        found = ids(Filters(english_only=True, genres=(35,)))

        assert found == [5]

    def test_the_switch_is_read_from_the_query_string(self):
        parse = lambda query: parse_filters(QueryDict(query)).english_only  # noqa: E731

        assert parse("english=1") is True
        assert parse("english=on") is True
        assert parse("") is False
        assert parse("english=0") is False
        assert parse("english=maybe") is False

    def test_the_page_shows_the_switch_and_applies_it(self, client):
        off = client.get("/").content.decode()
        on = client.get("/", {"english": "1"}).content.decode()

        assert 'name="english"' in off
        assert "Film français" in off
        assert "Film français" not in on
        assert "English film" in on
        assert 'name="english" value="1"\n             checked' in on

    def test_page_links_keep_the_switch(self, client):
        for i in range(10, 10 + PAGE_SIZE):
            add(i, f"English {i}", original_language="en")

        body = client.get("/", {"english": "1"}).content.decode()

        assert "english=1&page=2" in body


def nominate(film_id, category, won=False, nominee="", year=2000):
    from double_bill.catalogue.models import OscarNomination

    return OscarNomination.objects.create(
        film_id=film_id,
        category=category,
        won=won,
        nominee=nominee,
        ceremony_year=year,
    )


class TestAwards:
    def setup_method(self):
        add(1, "Picture winner", popularity=9.0)
        add(2, "Actor winner", popularity=8.0)
        add(3, "Cinematography nominee", popularity=7.0)
        add(4, "No awards", popularity=6.0)
        nominate(1, "best_picture", won=True)
        nominate(1, "best_actor", nominee="Someone")
        nominate(2, "best_actor", won=True, nominee="Winner")
        nominate(3, "best_cinematography", nominee="Camera Person")

    def test_any_oscar_means_nominated_or_won_in_any_saved_category(self):
        assert sorted(ids(Filters(award="any"))) == [1, 2, 3]

    def test_one_specific_category(self):
        assert sorted(ids(Filters(award="best_actor"))) == [1, 2]
        assert ids(Filters(award="best_picture")) == [1]
        assert ids(Filters(award="best_cinematography")) == [3]

    def test_a_film_with_several_nominations_appears_once(self):
        assert ids(Filters(award="any")).count(1) == 1

    def test_winners_only_within_a_category(self):
        assert ids(Filters(award="best_actor", won_only=True)) == [2]

    def test_winners_only_with_no_category_means_winners_of_any_oscar(self):
        assert sorted(ids(Filters(won_only=True))) == [1, 2]
        assert sorted(ids(Filters(award="any", won_only=True))) == [1, 2]

    def test_a_category_with_no_winners_gives_nothing(self):
        assert ids(Filters(award="best_cinematography", won_only=True)) == []

    def test_no_award_filter_keeps_every_film(self):
        assert sorted(ids(Filters())) == [1, 2, 3, 4]

    def test_combines_with_search_and_genre_filters(self):
        assert ids(Filters(award="any", q="winner")) == [1, 2]
        assert ids(Filters(award="any", q="winner", genres=(35,))) == []
        assert ids(Filters(award="best_actor", q="picture")) == [1]

    def test_the_cards_get_oscar_counts(self):
        films = {f.tmdb_id: f for f in search_films(Filters()).object_list}

        assert (films[1].oscar_noms, films[1].oscar_wins) == (2, 1)
        assert (films[3].oscar_noms, films[3].oscar_wins) == (1, 0)
        assert (films[4].oscar_noms, films[4].oscar_wins) == (0, 0)

    def test_the_options_list_only_saved_categories_in_order(self):
        from double_bill.catalogue.search import award_choices

        assert award_choices() == [
            ("", "All films"),
            ("any", "Any Oscar"),
            ("best_picture", "Best Picture"),
            ("best_actor", "Best Actor"),
            ("best_cinematography", "Best Cinematography"),
        ]

    def test_there_are_no_options_before_any_nominations_are_loaded(self):
        from double_bill.catalogue.models import OscarNomination
        from double_bill.catalogue.search import award_choices

        OscarNomination.objects.all().delete()

        assert award_choices() == []

    def test_the_award_is_read_from_the_query_string(self):
        def parse(query):
            return parse_filters(QueryDict(query))

        assert parse("award=any").award == "any"
        assert parse("award=best_actor&won=1") == Filters(
            award="best_actor", won_only=True
        )
        assert parse("award=not_a_category").award == ""
        assert parse("award=").award == ""
        assert parse("won=maybe").won_only is False

    def test_the_page_shows_the_award_options(self, client):
        body = client.get("/").content.decode()

        assert "<h3>Oscars</h3>" in body
        assert 'name="award" value="any"' in body
        assert 'name="award" value="best_cinematography"' in body
        assert 'name="award" value="best_director"' not in body
        assert 'name="won"' in body

    def test_choosing_an_award_filters_and_keeps_the_choice(self, client):
        body = client.get("/", {"award": "best_cinematography"}).content.decode()

        assert "Cinematography nominee" in body
        assert "Picture winner" not in body
        assert 'value="best_cinematography"\n                 checked' in body
        assert "1 film" in body

    def test_the_winners_switch_is_applied_and_checked(self, client):
        body = client.get("/", {"award": "any", "won": "1"}).content.decode()

        assert "Picture winner" in body and "Actor winner" in body
        assert "Cinematography nominee" not in body
        assert 'name="won" value="1"\n             checked' in body

    def test_cards_show_the_oscar_line(self, client):
        body = client.get("/").content.decode()

        assert "2 Oscar nominations, 1 won" in body
        assert "1 Oscar nomination</p>" in body

    def test_page_links_keep_the_award_choice(self, client):
        for i in range(10, 10 + PAGE_SIZE):
            add(i, f"Nominee {i}")
            nominate(i, "best_actor", nominee=f"Person {i}")

        body = client.get("/", {"award": "best_actor"}).content.decode()

        assert "award=best_actor&page=2" in body


def test_no_award_section_is_shown_when_there_are_no_nominations(client):
    add(1, "Film")

    assert "<h3>Oscars</h3>" not in client.get("/").content.decode()


def test_year_bounds_for_an_empty_database():
    first, last = year_bounds()

    assert first == 1900
    assert last == date.today().year

from double_bill.catalogue.models import OscarNomination, Person


def test_oscar_categories_cover_the_major_awards_plus_early_writing():
    assert len(OscarNomination.Category) == 10
    assert OscarNomination.Category.PICTURE.label == "Best Picture"
    assert OscarNomination.Category.CINEMATOGRAPHY.label == "Best Cinematography"


def test_gender_codes_match_tmdb():
    assert Person.Gender.UNSPECIFIED == 0
    assert Person.Gender.FEMALE == 1
    assert Person.Gender.MALE == 2
    assert Person.Gender.NON_BINARY == 3


def test_gender_display_label():
    assert Person(id=1, name="x", gender=2).get_gender_display() == "Male"
    assert Person(id=1, name="x", gender=3).get_gender_display() == "Non Binary"

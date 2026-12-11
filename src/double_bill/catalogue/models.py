from django.db import models

INGEST_STATUSES = ("pending", "fetched", "skipped", "not_found", "failed")


class Collection(models.Model):
    """A film franchise, for example "The Matrix Collection"."""

    id = models.IntegerField(primary_key=True)
    name = models.TextField()

    class Meta:
        db_table = "collections"

    def __str__(self) -> str:
        return self.name


class Genre(models.Model):
    id = models.IntegerField(primary_key=True)
    name = models.CharField(max_length=64)

    class Meta:
        db_table = "genres"

    def __str__(self) -> str:
        return self.name


class Keyword(models.Model):
    id = models.IntegerField(primary_key=True)
    name = models.TextField()

    class Meta:
        db_table = "keywords"

    def __str__(self) -> str:
        return self.name


class Person(models.Model):
    """An actor or crew member. One row per person, shared by cast and crew."""

    class Gender(models.IntegerChoices):
        """TMDB's gender codes. They describe the person, not the character."""

        # Not set, or not disclosed, so it is not always missing data.
        UNSPECIFIED = 0
        FEMALE = 1
        MALE = 2
        NON_BINARY = 3

    id = models.IntegerField(primary_key=True)
    name = models.TextField()
    original_name = models.TextField(null=True, blank=True)
    gender = models.SmallIntegerField(choices=Gender, null=True, blank=True)
    known_for_department = models.CharField(max_length=64, null=True, blank=True)
    popularity = models.FloatField(null=True, blank=True)
    profile_path = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        db_table = "people"

    def __str__(self) -> str:
        return self.name


class Film(models.Model):
    tmdb_id = models.IntegerField(primary_key=True)
    # Indexed but deliberately not unique: one bad value must not abort a bulk load.
    imdb_id = models.CharField(max_length=16, null=True, blank=True, db_index=True)
    title = models.TextField()
    original_title = models.TextField(null=True, blank=True)
    original_language = models.CharField(max_length=8, null=True, blank=True)
    release_date = models.DateField(null=True, blank=True, db_index=True)
    runtime = models.IntegerField(null=True, blank=True)
    overview = models.TextField(null=True, blank=True)
    tagline = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=32, null=True, blank=True)
    adult = models.BooleanField(default=False)
    budget = models.BigIntegerField(null=True, blank=True)
    revenue = models.BigIntegerField(null=True, blank=True)
    # Snapshot values: they change daily, so fetched_at records when they were read.
    popularity = models.FloatField(null=True, blank=True)
    vote_average = models.FloatField(null=True, blank=True)
    vote_count = models.IntegerField(null=True, blank=True, db_index=True)
    collection = models.ForeignKey(
        Collection,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="films",
    )
    uk_release_date = models.DateField(null=True, blank=True)
    uk_certification = models.CharField(max_length=32, null=True, blank=True)
    poster_path = models.CharField(max_length=255, null=True, blank=True)
    backdrop_path = models.CharField(max_length=255, null=True, blank=True)
    fetched_at = models.DateTimeField()

    genres = models.ManyToManyField(Genre, db_table="film_genres", related_name="films")
    keywords = models.ManyToManyField(
        Keyword, db_table="film_keywords", related_name="films"
    )

    class Meta:
        db_table = "films"

    def __str__(self) -> str:
        return self.title


class OscarNomination(models.Model):
    """An Oscar nomination for a film in one of the major categories."""

    class Category(models.TextChoices):
        PICTURE = "best_picture", "Best Picture"
        DIRECTOR = "best_director", "Best Director"
        ACTOR = "best_actor", "Best Actor"
        ACTRESS = "best_actress", "Best Actress"
        SUPPORTING_ACTOR = "best_supporting_actor", "Best Supporting Actor"
        SUPPORTING_ACTRESS = "best_supporting_actress", "Best Supporting Actress"
        ORIGINAL_SCREENPLAY = "original_screenplay", "Best Original Screenplay"
        ADAPTED_SCREENPLAY = "adapted_screenplay", "Best Adapted Screenplay"
        # Includes the separate black-and-white and colour awards (1939 to 1966).
        CINEMATOGRAPHY = "best_cinematography", "Best Cinematography"
        WRITING = "writing", "Best Writing (before 1930)"

    film = models.ForeignKey(
        Film, on_delete=models.CASCADE, related_name="oscar_nominations"
    )
    category = models.CharField(max_length=32, choices=Category, db_index=True)
    # The year of the ceremony, not of the film. Missing for about 4% of rows.
    ceremony_year = models.SmallIntegerField(null=True, blank=True)
    # A winner is also a nominee, so every row counts as a nomination.
    won = models.BooleanField(default=False, db_index=True)
    # The nominated person. Empty for Best Picture, which is awarded to the film.
    nominee = models.TextField(blank=True, default="")

    class Meta:
        db_table = "film_oscar_nominations"
        constraints = [
            models.UniqueConstraint(
                fields=["film", "category", "ceremony_year", "nominee"],
                name="uq_oscar_nomination",
                # A missing year must still count as a duplicate.
                nulls_distinct=False,
            )
        ]


class RawResponse(models.Model):
    """The full TMDB response, so any column can be re-derived without refetching."""

    film = models.OneToOneField(
        Film,
        primary_key=True,
        db_column="tmdb_id",
        on_delete=models.CASCADE,
        related_name="raw",
    )
    payload = models.JSONField()
    fetched_at = models.DateTimeField()

    class Meta:
        db_table = "film_raw"


class Cast(models.Model):
    """A cast credit. TMDB joins one person's several roles into one credit."""

    credit_id = models.CharField(max_length=32, primary_key=True)
    film = models.ForeignKey(Film, on_delete=models.CASCADE, related_name="cast")
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name="cast_credits"
    )
    character = models.TextField(null=True, blank=True)
    billing_order = models.SmallIntegerField()

    class Meta:
        db_table = "film_cast"


class Crew(models.Model):
    """A core crew credit. The same person can have several jobs on one film."""

    credit_id = models.CharField(max_length=32, primary_key=True)
    film = models.ForeignKey(Film, on_delete=models.CASCADE, related_name="crew")
    person = models.ForeignKey(
        Person, on_delete=models.PROTECT, related_name="crew_credits"
    )
    department = models.CharField(max_length=64, null=True, blank=True)
    job = models.CharField(max_length=128, db_index=True)

    class Meta:
        db_table = "film_crew"


class AlternativeTitle(models.Model):
    film = models.ForeignKey(
        Film, on_delete=models.CASCADE, related_name="alternative_titles"
    )
    title = models.TextField()
    # Empty string, not NULL, when TMDB gives no country, so the unique
    # constraint still catches duplicates.
    # Normally a two-letter code, but TMDB sometimes gives a country name instead.
    country = models.CharField(max_length=100, blank=True, default="")
    # Free text on TMDB's side: it often holds a note, not just a short label.
    type = models.TextField(blank=True, default="")

    class Meta:
        db_table = "film_alternative_titles"
        constraints = [
            models.UniqueConstraint(
                fields=["film", "title", "country"], name="uq_film_alt_title_country"
            )
        ]


class IngestQueue(models.Model):
    """Work list for the bulk fetch. Not film data, and no foreign key to films."""

    class Status(models.TextChoices):
        PENDING = "pending"
        FETCHED = "fetched"
        # Fetched but not stored: not a released feature film (see skip_reason).
        SKIPPED = "skipped"
        NOT_FOUND = "not_found"
        FAILED = "failed"

    tmdb_id = models.IntegerField(primary_key=True)
    popularity = models.FloatField(null=True, blank=True)
    # Why the film is queued. A film can qualify through both routes.
    in_popularity_top = models.BooleanField(default=False)
    oscar_nominee = models.BooleanField(default=False)
    # The daily TMDB export the popularity ranking came from.
    export_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=Status, default=Status.PENDING, db_index=True
    )
    attempts = models.IntegerField(default=0)
    # Set when status is skipped: not_released, tv_movie, short or no_runtime.
    skip_reason = models.CharField(max_length=32, null=True, blank=True)
    last_error = models.TextField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ingest_queue"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=INGEST_STATUSES),
                name="ingest_queue_status_valid",
            )
        ]

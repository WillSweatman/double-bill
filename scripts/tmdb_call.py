from double_bill.config import load_settings
from double_bill.ingest.tmdb import TmdbClient

# make an api call for the film the matrix via id
movie_id = 603  # The Matrix (1999)
settings = load_settings()
with TmdbClient(settings.tmdb_read_access_token) as client:
    response = client.check_authentication()
    print(response)
    movie = client.get_movie(movie_id)
    print(movie)

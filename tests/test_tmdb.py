import httpx
import pytest

from double_bill.ingest.tmdb import TmdbClient, TmdbError, TmdbNotFoundError


def make_client(handler, sleeps=None):
    sleeps = sleeps if sleeps is not None else []
    return TmdbClient(
        "secret", transport=httpx.MockTransport(handler), sleep=sleeps.append
    )


def test_sends_bearer_token_and_search_params():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["Authorization"]
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"results": [{"id": 603}]})

    results = make_client(handler).search_movie("The Matrix", 1999)

    print(seen["params"])
    assert seen["auth"] == "Bearer secret"
    assert seen["params"]["query"] == "The Matrix"
    assert seen["params"]["year"] == "1999"
    assert results == [{"id": 603}]


def test_get_movie_appends_every_block_the_loader_needs():
    def handler(request):
        assert request.url.path == "/3/movie/603"
        assert request.url.params["append_to_response"] == (
            "credits,keywords,alternative_titles,release_dates"
        )
        return httpx.Response(200, json={"id": 603})

    assert make_client(handler).get_movie(603) == {"id": 603}


def test_a_missing_film_raises_not_found():
    client = make_client(lambda request: httpx.Response(404))

    with pytest.raises(TmdbNotFoundError):
        client.get_movie(1)


def test_not_found_is_still_a_tmdb_error():
    assert issubclass(TmdbNotFoundError, TmdbError)


def test_retries_after_rate_limit():
    calls = []
    sleeps = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, json={"success": True})

    assert make_client(handler, sleeps).check_authentication() is True
    assert sleeps == [2.0]


def test_unauthorised_raises_clear_error():
    client = make_client(lambda request: httpx.Response(401))

    with pytest.raises(TmdbError, match="401"):
        client.check_authentication()

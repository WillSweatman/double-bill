import ssl
import time
from typing import Any

import httpx
import truststore

BASE_URL = "https://api.themoviedb.org/3"
MAX_RETRIES = 3


MOVIE_EXTRAS = "credits,keywords,alternative_titles,release_dates"


class TmdbError(RuntimeError):
    """Raised when TMDB returns an unrecoverable error."""


class TmdbNotFoundError(TmdbError):
    """Raised when TMDB has no such record, for example a deleted film."""


class TmdbClient:
    """Thin client for the TMDB v3 API, authenticated with a read access token."""

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        self._client = httpx.Client(
            base_url=BASE_URL,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=15.0,
            # Use the operating system trust store so corporate root certificates work.
            verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            transport=transport,
        )
        self._sleep = sleep

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "TmdbClient":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES + 1):
            response = self._client.get(path, params=params)
            if response.status_code == 429 and attempt < MAX_RETRIES:
                # Back off for as long as TMDB asks before retrying.
                self._sleep(float(response.headers.get("Retry-After", 1)))
                continue
            if response.status_code >= 500 and attempt < MAX_RETRIES:
                self._sleep(2**attempt)
                continue
            if response.status_code == 401:
                raise TmdbError("TMDB rejected the token (401). Check the token.")
            if response.status_code == 404:
                raise TmdbNotFoundError(f"TMDB returned 404 for {path}.")
            if response.status_code >= 400:
                raise TmdbError(f"TMDB returned {response.status_code} for {path}.")
            return response.json()
        raise TmdbError(f"TMDB request to {path} failed after retries.")

    def check_authentication(self) -> bool:
        return bool(self._get("/authentication").get("success"))

    def search_movie(self, title: str, year: int | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"query": title, "include_adult": "false"}
        if year is not None:
            params["year"] = year
        return self._get("/search/movie", params)["results"]

    def get_movie(self, tmdb_id: int) -> dict[str, Any]:
        """Fetch film details with the extra blocks in a single request."""
        return self._get(f"/movie/{tmdb_id}", {"append_to_response": MOVIE_EXTRAS})

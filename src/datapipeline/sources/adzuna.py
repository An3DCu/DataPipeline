"""Adzuna's search API. One call asks for one page of one category in one country."""

from dataclasses import dataclass
from typing import Any

import requests

from datapipeline.config import (
    CATEGORIES,
    COUNTRIES,
    IT_CATEGORY,
    IT_PAGES,
    PAGES,
    RESULTS_PER_PAGE,
    AdzunaKeys,
)

API = "https://api.adzuna.com/v1/api/jobs"
TIMEOUT_SECONDS = 30


def pages_for(category: str) -> int:
    return IT_PAGES if category == IT_CATEGORY else PAGES


def plan_sweep() -> list[dict[str, Any]]:
    """Every page of a sweep. It goes country by country and category by category."""
    return [
        {"country": country, "category": category, "page": page}
        for country in COUNTRIES
        for category in CATEGORIES
        for page in range(1, pages_for(category) + 1)
    ]


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes
    retry_after: float | None


class Unreachable(Exception):
    """No answer came back. The message never holds the address. The address carries the key."""


def retry_after_seconds(value: str | None) -> float | None:
    """A Retry-After header in seconds. A date or anything else unreadable is None."""
    if value is None or not value.strip().isdigit():
        return None
    return float(value.strip())


class AdzunaClient:
    def __init__(self, keys: AdzunaKeys, session: Any = None) -> None:
        self._keys = keys
        self._session = session or requests.Session()

    def fetch(self, request: dict[str, Any]) -> Answer:
        """Asks for one page. The newest ads come first."""
        url = f"{API}/{request['country']}/search/{request['page']}"
        params = {
            "app_id": self._keys.app_id,
            "app_key": self._keys.app_key,
            "category": request["category"],
            "results_per_page": RESULTS_PER_PAGE,
            "sort_by": "date",
        }
        try:
            response = self._session.get(url, params=params, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as error:
            # The error's own text can hold the full address. Only its kind goes on.
            # Raising outside the except block keeps the original out of the traceback.
            kind = type(error).__name__
        else:
            return Answer(
                status=response.status_code,
                body=response.content,
                retry_after=retry_after_seconds(response.headers.get("Retry-After")),
            )
        raise Unreachable(kind)

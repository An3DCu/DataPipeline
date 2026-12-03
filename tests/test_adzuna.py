"""The sweep's plan and the client that asks Adzuna. No test here reaches Adzuna."""

import requests

from datapipeline.config import CATEGORIES, COUNTRIES, SKIPPED_CATEGORIES, AdzunaKeys
from datapipeline.sources.adzuna import (
    AdzunaClient,
    Unreachable,
    plan_sweep,
    retry_after_seconds,
)

KEYS = AdzunaKeys("made-up-id", "made-up-key-0123456789")


class FakeResponse:
    def __init__(self, status, body=b"{}", headers=None):
        self.status_code = status
        self.content = body
        self.headers = headers or {}


class FakeSession:
    """Answers like requests.Session. It remembers what it was asked."""

    def __init__(self, response=None, error=None):
        self.response = response or FakeResponse(200)
        self.error = error
        self.asked = []

    def get(self, url, params, timeout):
        self.asked.append((url, params, timeout))
        if self.error:
            raise self.error
        return self.response


def test_the_27_categories_leave_out_the_three_that_cut_across():
    assert len(CATEGORIES) == 27
    assert not set(CATEGORIES) & set(SKIPPED_CATEGORIES)
    assert "it-jobs" in CATEGORIES


def test_a_sweep_is_496_calls_and_62_per_country():
    plan = plan_sweep()
    assert len(plan) == 496
    for country in COUNTRIES:
        assert sum(1 for request in plan if request["country"] == country) == 62


def test_it_gets_10_pages_and_every_other_category_2():
    plan = plan_sweep()
    it_pages = [r["page"] for r in plan if r["country"] == "pl" and r["category"] == "it-jobs"]
    sales_pages = [
        r["page"] for r in plan if r["country"] == "pl" and r["category"] == "sales-jobs"
    ]
    assert it_pages == list(range(1, 11))
    assert sales_pages == [1, 2]


def test_a_sweep_goes_country_by_country():
    plan = plan_sweep()
    assert plan[0] == {"country": "de", "category": "accounting-finance-jobs", "page": 1}
    assert plan[-1] == {"country": "us", "category": "travel-jobs", "page": 2}
    assert [request["country"] for request in plan[::62]] == list(COUNTRIES)


def test_the_client_asks_for_50_ads_newest_first():
    session = FakeSession(FakeResponse(200, b'{"results": []}'))
    answer = AdzunaClient(KEYS, session).fetch({"country": "at", "category": "it-jobs", "page": 3})
    url, params, timeout = session.asked[0]
    assert url == "https://api.adzuna.com/v1/api/jobs/at/search/3"
    assert params == {
        "app_id": "made-up-id",
        "app_key": "made-up-key-0123456789",
        "category": "it-jobs",
        "results_per_page": 50,
        "sort_by": "date",
    }
    assert timeout == 30
    assert (answer.status, answer.body, answer.retry_after) == (200, b'{"results": []}', None)


def test_the_client_reads_retry_after():
    session = FakeSession(FakeResponse(429, b"", {"Retry-After": "30"}))
    answer = AdzunaClient(KEYS, session).fetch({"country": "de", "category": "it-jobs", "page": 1})
    assert (answer.status, answer.retry_after) == (429, 30.0)


def test_retry_after_is_read_only_in_seconds():
    assert retry_after_seconds("12") == 12.0
    assert retry_after_seconds(" 7 ") == 7.0
    assert retry_after_seconds(None) is None
    assert retry_after_seconds("Wed, 21 Oct 2026 07:28:00 GMT") is None


def test_no_answer_never_repeats_the_address_or_the_key():
    leak = "https://api.adzuna.com/v1/api/jobs/de/search/1?app_key=made-up-key-0123456789"
    session = FakeSession(error=requests.ConnectionError(f"Max retries exceeded with url: {leak}"))
    try:
        AdzunaClient(KEYS, session).fetch({"country": "de", "category": "it-jobs", "page": 1})
    except Unreachable as error:
        assert str(error) == "ConnectionError"
        assert error.__context__ is None
        assert error.__cause__ is None
    else:
        raise AssertionError("Unreachable wasn't raised.")


def test_the_keys_never_show_in_their_printed_form():
    assert "made-up" not in repr(KEYS)
    assert "made-up" not in str(KEYS)

"""The collector against the Compose MongoDB. A made-up Adzuna answers.

`uv run pytest -m stores` runs these tests.
"""

import json
from datetime import UTC, datetime

import pytest

from conftest import adzuna_page, adzuna_result
from datapipeline.collect import Collector
from datapipeline.config import AdzunaKeys
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources.adzuna import AdzunaClient, Answer, Unreachable

pytestmark = pytest.mark.stores

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
KEY = "made-up-key-0123456789"


def page(category, number, country="de"):
    return {"country": country, "category": category, "page": number}


def ads(count, first_id=4000000000):
    return [adzuna_result(id=str(first_id + n)) for n in range(count)]


def ok(results):
    return Answer(200, adzuna_page(results), None)


def status(code, retry_after=None):
    return Answer(code, b"", retry_after)


class FakeAdzuna:
    """Hands out its answers in order. It remembers each request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def fetch(self, request):
        self.asked.append(dict(request))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def collector(store, client, plan, limit=1500):
    lines, sleeps = [], []
    machine = Collector(
        store, client, limit, plan=plan, out=lines.append, sleep=sleeps.append, now=lambda: NOW
    )
    return machine, lines, sleeps


def statuses(store):
    return [call["status"] for call in store.calls.find().sort("_id")]


def test_a_short_page_ends_its_category(store):
    client = FakeAdzuna(ok(ads(50)), ok(ads(10, first_id=5000000000)))
    plan = [page("it-jobs", n) for n in (1, 2, 3)]
    machine, lines, sleeps = collector(store, client, plan)
    assert machine.run() == COMPLETE
    assert client.asked == plan[:2]
    assert sleeps == [1.0]
    assert lines == [
        "Collecting run r0001: 1 country, 1 category, 3 calls.",
        "Calls left this month: 1,500 of 1,500.",
        "",
        "country  calls    ads    new  seen again",
        "de           2     60     60           0",
        "all          2     60     60           0",
        "",
        "The batch is complete. Calls left this month: 1,498.",
    ]
    assert store.runs.find_one({"_id": "r0001"})["state"] == COMPLETE


def test_a_429_waits_and_tries_again(store):
    client = FakeAdzuna(status(429), status(429, retry_after=30), ok(ads(1)))
    machine, lines, sleeps = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == COMPLETE
    assert sleeps == [5, 30.0]
    assert statuses(store) == [429, 429, 200]
    assert lines[4] == "de           3      1      1           0"


def test_five_429s_save_the_batch_as_partial(store):
    client = FakeAdzuna(*[status(429)] * 5)
    machine, lines, sleeps = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == PARTIAL
    assert sleeps == [5, 10, 20, 40]
    assert lines[-5:] == [
        "all          5      0      0           0",
        "",
        "The batch is partial. It stopped at de / it-jobs page 1.",
        "Adzuna answered 429 five times.",
        "Run collect again to finish it. Calls left this month: 1,495.",
    ]
    run = store.runs.find_one({"_id": "r0001"})
    assert (run["state"], run["stopped_at"]) == (PARTIAL, page("it-jobs", 1))


def test_a_page_that_never_answers_gets_five_tries(store):
    client = FakeAdzuna(*[Unreachable("ConnectTimeout")] * 5)
    machine, lines, _ = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == PARTIAL
    assert statuses(store) == [None] * 5
    assert lines[-2] == "Adzuna didn't answer after five tries."


def test_a_5xx_gets_the_same_tries_as_a_429(store):
    client = FakeAdzuna(status(503), status(500), ok(ads(1)))
    machine, _, sleeps = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == COMPLETE
    assert sleeps == [5, 10]


def test_a_turned_down_key_stops_at_once(store):
    client = FakeAdzuna(status(401))
    machine, lines, sleeps = collector(store, client, [page("it-jobs", n) for n in (1, 2)])
    assert machine.run() == PARTIAL
    assert sleeps == []
    assert statuses(store) == [401]
    assert lines[-2] == (
        "Adzuna turned the id or key down. Check ADZUNA_APP_ID and ADZUNA_APP_KEY in .env."
    )


def test_another_4xx_stops_the_batch(store):
    client = FakeAdzuna(status(404))
    machine, lines, _ = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == PARTIAL
    assert lines[-2] == "Adzuna answered 404."


def test_an_answer_that_is_not_json_stops_the_batch(store):
    client = FakeAdzuna(Answer(200, b"<html>busy</html>", None))
    machine, lines, _ = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == PARTIAL
    assert lines[-2] == "Adzuna's answer wasn't JSON."
    assert store.pages.count_documents({}) == 0


def test_a_sweep_that_does_not_fit_never_starts(store):
    client = FakeAdzuna()
    machine, lines, _ = collector(store, client, [page("it-jobs", n) for n in (1, 2, 3)], limit=2)
    assert machine.run() is None
    assert lines == ["This sweep needs 3 calls. The month has 2 left. Nothing was called."]
    assert client.asked == []
    assert store.runs.count_documents({}) == 0


def test_calls_running_out_mid_sweep_save_a_partial_that_resumes(store):
    plan = [page("it-jobs", 1), page("it-jobs", 2)]
    first, lines, _ = collector(store, FakeAdzuna(status(429), ok(ads(50))), plan, limit=2)
    assert first.run() == PARTIAL
    assert lines[-3:] == [
        "The batch is partial. It stopped at de / it-jobs page 2.",
        "The month's calls ran out.",
        "Run collect again to finish it. Calls left this month: 0.",
    ]

    client = FakeAdzuna(ok(ads(3, first_id=5000000000)))
    second, lines, _ = collector(store, client, plan, limit=3)
    assert second.run() == COMPLETE
    assert client.asked == [page("it-jobs", 2)]
    assert lines[:2] == [
        "Resuming run r0001 at de / it-jobs page 2: 1 call left in it.",
        "Calls left this month: 1 of 3.",
    ]
    assert lines[4] == "de           1      3      3           0"
    assert store.runs.count_documents({}) == 1
    assert store.runs.find_one({"_id": "r0001"})["state"] == COMPLETE
    assert store.pages.count_documents({"run": "r0001"}) == 2


def test_a_run_left_running_is_resumed(store):
    store.start_run(NOW)
    client = FakeAdzuna(ok(ads(1)))
    machine, lines, _ = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == COMPLETE
    assert lines[0] == "Resuming run r0001 at de / it-jobs page 1: 1 call left in it."
    assert store.runs.count_documents({}) == 1


def test_ctrl_c_saves_the_batch_as_partial(store):
    client = FakeAdzuna(ok(ads(50)), KeyboardInterrupt())
    machine, lines, _ = collector(store, client, [page("it-jobs", n) for n in (1, 2)])
    assert machine.run() == PARTIAL
    assert lines[-3:-1] == [
        "The batch is partial. It stopped at de / it-jobs page 2.",
        "It was stopped by hand.",
    ]
    assert store.runs.find_one({"_id": "r0001"})["stopped_at"] == page("it-jobs", 2)


def test_an_ad_from_an_earlier_run_counts_as_seen_again(store):
    plan = [page("it-jobs", 1)]
    collector(store, FakeAdzuna(ok(ads(2))), plan)[0].run()
    machine, lines, _ = collector(store, FakeAdzuna(ok(ads(3))), plan)
    assert machine.run() == COMPLETE
    assert lines[0] == "Collecting run r0002: 1 country, 1 category, 1 call."
    assert lines[4] == "de           1      3      1           2"


def test_each_country_gets_its_own_row(store):
    plan = [page("it-jobs", 1), page("it-jobs", 1, country="at")]
    client = FakeAdzuna(ok(ads(2)), ok(ads(1, first_id=6000000000)))
    machine, lines, _ = collector(store, client, plan)
    assert machine.run() == COMPLETE
    assert lines[3:7] == [
        "country  calls    ads    new  seen again",
        "de           1      2      2           0",
        "at           1      1      1           0",
        "all          2      3      3           0",
    ]
    assert lines[0] == "Collecting run r0001: 2 countries, 1 category, 2 calls."


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self.content = body
        self.headers = {}


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)

    def get(self, url, params, timeout):
        return self.responses.pop(0)


def test_the_key_never_reaches_mongodb_or_the_output(store):
    session = FakeSession(FakeResponse(429, b""), FakeResponse(200, adzuna_page(ads(1))))
    client = AdzunaClient(AdzunaKeys("made-up-id", KEY), session)
    machine, lines, _ = collector(store, client, [page("it-jobs", 1)])
    assert machine.run() == COMPLETE
    assert KEY not in "\n".join(lines)
    for collection in (store.runs, store.pages, store.ads, store.calls):
        for document in collection.find({}, {"_id": False}):
            assert KEY not in json.dumps(document, default=str)


def test_the_room_is_known_before_a_sweep(store):
    plan = [page("it-jobs", n) for n in (1, 2, 3)]
    assert collector(store, None, plan, limit=3)[0].no_room() is None
    assert collector(store, None, plan, limit=2)[0].no_room() == (
        "This sweep needs 3 calls. The month has 2 left. Nothing was called."
    )
    assert store.runs.count_documents({}) == 0

    # A sweep that stopped only needs its last two pages.
    client = FakeAdzuna(ok(ads(50)), KeyboardInterrupt())
    assert collector(store, client, plan, limit=3)[0].run() == PARTIAL
    used = store.calls_used(NOW)
    assert collector(store, None, plan, limit=used + 2)[0].no_room() is None
    assert collector(store, None, plan, limit=used + 1)[0].no_room() == (
        "This sweep needs 2 calls. The month has 1 left. Nothing was called."
    )

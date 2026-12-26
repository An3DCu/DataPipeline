"""The raw store against the Compose MongoDB. `uv run pytest -m stores` runs them.

These tests work in test.raw.* collections and drop them afterwards.
"""

from datetime import UTC, datetime, timedelta

import pytest

from conftest import adzuna_page, adzuna_result
from datapipeline.runs import COMPLETE, PARTIAL, RUNNING
from datapipeline.trail import page_sha256

pytestmark = pytest.mark.stores

FIRST = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
SECOND = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)
REQUEST = {"country": "de", "category": "it-jobs", "page": 1}


def test_runs_count_up_and_keep_their_state(store):
    first = store.start_run(FIRST)
    second = store.start_run(SECOND)
    assert (first, second) == ("r0001", "r0002")
    assert store.runs.find_one({"_id": first})["state"] == RUNNING
    store.finish_run(
        first, PARTIAL, SECOND, stopped_at={"country": "fr", "category": "it-jobs", "page": 3}
    )
    run = store.runs.find_one({"_id": first})
    assert run["state"] == PARTIAL
    assert run["stopped_at"]["country"] == "fr"


def test_a_run_state_must_be_known(store):
    run = store.start_run(FIRST)
    with pytest.raises(ValueError):
        store.finish_run(run, "done", FIRST)


def test_a_page_keeps_the_hash_of_the_bytes_received(store):
    run = store.start_run(FIRST)
    body = adzuna_page([adzuna_result()])
    page_id, sha, parsed = store.save_page(run, REQUEST, body, FIRST)
    saved = store.pages.find_one({"_id": page_id})
    assert sha == page_sha256(body)
    assert saved["sha256"] == sha
    assert saved["ad_count"] == 1
    assert saved["body"]["results"][0]["adref"] == "made-up-adref"
    assert saved["request"] == REQUEST


def test_an_ad_seen_again_gets_a_sighting_with_its_old_values(store):
    run1 = store.start_run(FIRST)
    body1 = adzuna_page([adzuna_result()])
    page1, sha1, parsed1 = store.save_page(run1, REQUEST, body1, FIRST)
    assert store.record_ads(run1, page1, sha1, REQUEST, parsed1["results"], FIRST) == {
        "new": 1,
        "seen_again": 0,
    }
    store.finish_run(run1, COMPLETE, FIRST)

    run2 = store.start_run(SECOND)
    body2 = adzuna_page([adzuna_result(title="Senior Data Engineer", salary_max=80000)])
    page2, sha2, parsed2 = store.save_page(run2, REQUEST, body2, SECOND)
    assert store.record_ads(run2, page2, sha2, REQUEST, parsed2["results"], SECOND) == {
        "new": 0,
        "seen_again": 1,
    }

    ad = store.ads.find_one({"_id": "adzuna:4000000001"})
    assert ad["title"] == "Senior Data Engineer"
    assert ad["salary_max"] == 80000.0
    assert (ad["first_seen"], ad["last_seen"], ad["times_seen"]) == ("r0001", "r0002", 2)
    first, second = ad["trail"]["sightings"]
    assert (first["run"], first["raw_page"], first["page_sha256"]) == ("r0001", page1, sha1)
    assert first["changed"] == {}
    assert (second["run"], second["raw_page"], second["page_sha256"]) == ("r0002", page2, sha2)
    assert second["changed"] == {"title": "Data Engineer (m/w/d)", "salary_max": 70000.0}
    assert ad["trail"].keys() == {"source", "sightings"}


def test_an_unchanged_ad_seen_again_notes_no_changes(store):
    run1 = store.start_run(FIRST)
    page1, sha1, parsed1 = store.save_page(run1, REQUEST, adzuna_page([adzuna_result()]), FIRST)
    store.record_ads(run1, page1, sha1, REQUEST, parsed1["results"], FIRST)
    run2 = store.start_run(SECOND)
    page2, sha2, parsed2 = store.save_page(run2, REQUEST, adzuna_page([adzuna_result()]), SECOND)
    store.record_ads(run2, page2, sha2, REQUEST, parsed2["results"], SECOND)
    ad = store.ads.find_one({"_id": "adzuna:4000000001"})
    assert ad["trail"]["sightings"][1]["changed"] == {}
    assert store.ads.count_documents({}) == 1


def test_a_new_se_updates_the_link_and_notes_no_change(store):
    link = "https://www.adzuna.de/land/ad/4000000001?se={}&v=AB12"
    for at, se in ((FIRST, "FIRST"), (SECOND, "SECOND")):
        run = store.start_run(at)
        body = adzuna_page([adzuna_result(redirect_url=link.format(se))])
        page, sha, parsed = store.save_page(run, REQUEST, body, at)
        store.record_ads(run, page, sha, REQUEST, parsed["results"], at)
    ad = store.ads.find_one({"_id": "adzuna:4000000001"})
    assert ad["url"] == link.format("SECOND")
    assert [s["changed"] for s in ad["trail"]["sightings"]] == [{}, {}]


def test_calls_count_in_their_own_utc_month(store):
    new_year = datetime(2027, 1, 1, tzinfo=UTC)
    store.record_call("r0001", REQUEST, 200, datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC))
    store.record_call("r0001", REQUEST, 429, new_year - timedelta(minutes=30))
    store.record_call("r0002", REQUEST, None, new_year)
    assert store.calls_used(datetime(2026, 12, 15, tzinfo=UTC)) == 2
    assert store.calls_used(datetime(2027, 1, 10, tzinfo=UTC)) == 1
    assert store.calls_used(datetime(2027, 2, 1, tzinfo=UTC)) == 0


def test_a_call_keeps_its_run_request_status_and_time(store):
    at = datetime(2026, 12, 3, 10, 14, 2, tzinfo=UTC)
    store.record_call("r0002", REQUEST, None, at)
    call = store.calls.find_one({}, {"_id": False})
    assert call == {"run": "r0002", "request": REQUEST, "status": None, "at": at}


def test_a_call_never_stores_the_key(store):
    with pytest.raises(ValueError, match="never hold the Adzuna id or key"):
        store.record_call("r0001", {**REQUEST, "app_key": "made-up"}, 200, FIRST)
    assert store.calls.count_documents({}) == 0


def test_a_robots_fetch_keeps_its_site_run_body_and_hash(store):
    body = b"User-agent: *\nDisallow:\n"
    robots_id = store.save_robots(
        "r0002", "https://www.example.com", "https://www.example.com/robots.txt", 200, body, FIRST
    )
    saved = store.robots.find_one({"_id": robots_id}, {"_id": False})
    assert saved == {
        "site": "https://www.example.com",
        "run": "r0002",
        "url": "https://www.example.com/robots.txt",
        "status": 200,
        "body": "User-agent: *\nDisallow:\n",
        "sha256": page_sha256(body),
        "fetched_at": FIRST,
    }


def test_the_last_complete_run_of_each_source(store):
    assert store.last_complete_runs() == {}
    for source, state in (
        ("adzuna", COMPLETE),
        ("workingnomads", COMPLETE),
        ("adzuna", COMPLETE),
        ("document", COMPLETE),
        ("workingnomads", PARTIAL),
        ("adzuna", PARTIAL),
        ("reread", COMPLETE),
    ):
        store.finish_run(store.start_run(FIRST, source), state, FIRST)
    assert store.last_complete_runs() == {"adzuna": "r0003", "workingnomads": "r0002"}


def test_a_run_without_a_source_is_adzunas(store):
    run = store.start_run(FIRST)
    store.finish_run(run, COMPLETE, FIRST)
    store.runs.update_one({"_id": run}, {"$unset": {"source": ""}})
    assert store.last_complete_runs() == {"adzuna": run}


def test_what_the_search_index_reads(store, clean_ads):
    run = store.start_run(FIRST)
    assert store.run_days() == {run: f"{FIRST:%Y-%m-%d}"}
    store.finish_run(run, COMPLETE, SECOND)
    assert store.run_days() == {run: f"{SECOND:%Y-%m-%d}"}
    parts = [("video", "Two", 0.0), ("video", "One", 60.0), ("audio", "One", 0.0)]
    parts.append(("video", "One", 0.0))
    store.transcripts.insert_many({"source": s, "title": t, "start": at} for s, t, at in parts)
    assert [(p["title"], p["start"]) for p in store.film_parts()] == [
        ("One", 0.0),
        ("One", 60.0),
        ("Two", 0.0),
    ]
    store.files.insert_many({"source": s, "manifest": {"title": s}} for s in ("image", "video"))
    assert [photo["manifest"]["title"] for photo in store.photos()] == ["image"]


def test_every_rebuild_gives_clean_ads_another_stamp(clean_ads):
    assert clean_ads.stamp() == ""
    stamps = []
    for _ in range(2):
        clean_ads.fill([{"_id": "adzuna:1"}])
        clean_ads.swap()
        stamps.append(clean_ads.stamp())
    assert "" not in stamps
    assert stamps[0] != stamps[1]
    clean_ads.fill([{"_id": "adzuna:2"}])
    clean_ads.discard()
    assert clean_ads.stamp() == stamps[1]

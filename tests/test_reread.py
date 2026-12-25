"""Rereading the stored pages and files in the Compose MongoDB.

`uv run pytest -m stores` runs these tests. Everything in them is made up.
"""

import json
from datetime import UTC, datetime

import pytest

from datapipeline.reread import Rereader
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.schema import AD_FIELDS

pytestmark = pytest.mark.stores

CRAWLED = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
SITE = "https://www.workingnomads.com"
A = SITE + "/jobs/data-engineer-acme-2000001"
B = SITE + "/jobs/sales-lead-acme-2000002"

FLYER = """Data-engineer
Kanal Werks
Amsterdam, Nederland
{text}
Salaris: EUR 3.800 tot 4.600 per maand"""


def job_page(title, place="EMEA", posted="Posted 5 hours ago", block=None):
    script = f'<script type="application/ld+json">{json.dumps(block)}</script>' if block else ""
    return f"""<html><head>{script}
<meta property="og:title" content="[Remote Job] {title} at Acme Remote | Working Nomads">
</head><body><h1>{title}</h1><div class="jd-meta-lines">
<div class="jd-meta-line"><i class="fa fa-map-marker"></i>{place}</div>
<div class="jd-meta-line"><i class="fa fa-calendar"></i>{posted}</div></div></body></html>"""


BLOCK = {
    "@type": "JobPosting",
    "title": "Data Engineer",
    "datePosted": "2026-12-01T08:00:00+00:00",
    "hiringOrganization": {"name": "Acme Remote"},
    "applicantLocationRequirements": [{"name": "Austria"}, {"name": "Belgium"}],
    "baseSalary": {
        "currency": "EUR",
        "value": {"minValue": 60000, "maxValue": 70000, "unitText": "YEAR"},
    },
}


def crawl(store, *pages):
    """Keeps pages the way a crawl does and returns their ids."""
    run_id = store.start_run(CRAWLED, "workingnomads")
    kept = []
    for url, html in pages:
        kept.append(
            store.save_html_page(
                run_id, "workingnomads", "job", {"url": url}, html.encode(), CRAWLED
            )
        )
    return run_id, kept


def old_ad(source_id, **values):
    """An ad as version 0.3 stored it. It has no salary_period."""
    fields = dict.fromkeys(AD_FIELDS) | {
        "source": "workingnomads",
        "source_id": source_id,
        "title": "Data Engineer",
        "company": "Acme Remote",
        "location": "Austria",
        "country": "at",
        "posted_at": datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
        "url": A,
    }
    del fields["salary_period"]
    return fields | values


def reread(store):
    lines = []
    state = Rereader(store, out=lines.append, now=lambda: LATER).run()
    return state, lines


def test_a_reread_corrects_one_ad_and_adds_another(store):
    run_id, ((page_a, sha), (page_b, _)) = crawl(
        store, (A, job_page("Data Engineer", block=BLOCK)), (B, job_page("Sales Lead", "UK"))
    )
    store.record_ad(run_id, page_a, sha, {"url": A}, old_ad("2000001"), CRAWLED)
    state, lines = reread(store)
    assert state == COMPLETE
    assert lines == [
        "Rereading run r0002: 2 job pages, 0 documents and 0 scans from the store.",
        "",
        "source         read    ads  changed    new",
        "workingnomads     2      2        1      1",
        "document          0      0        0      0",
        "scan              0      0        0      0",
        "all               2      2        1      1",
        "",
        "The batch is complete.",
    ]
    corrected = store.ads.find_one({"_id": "workingnomads:2000001"})
    assert (corrected["location"], corrected["country"]) == ("EMEA", None)
    assert (corrected["salary_min"], corrected["salary_period"]) == (60000.0, "year")
    assert corrected["posted_at"] == datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    seen = (corrected["first_seen"], corrected["last_seen"], corrected["times_seen"])
    assert seen == ("r0001", "r0001", 1)
    assert len(corrected["trail"]["sightings"]) == 1
    assert corrected["trail"]["rereads"] == [
        {
            "run": "r0002",
            "raw_page": page_a,
            "at": LATER,
            "read_from": "block",
            "changed": {
                "country": "at",
                "location": "Austria",
                "salary_min": None,
                "salary_max": None,
                "currency": None,
                "salary_is_estimate": None,
                "salary_period": None,
            },
        }
    ]
    added = store.ads.find_one({"_id": "workingnomads:2000002"})
    assert (added["title"], added["country"]) == ("Sales Lead", "gb")
    # Five hours before the page was fetched.
    assert added["posted_at"] == datetime(2026, 12, 4, 4, 0, tzinfo=UTC)
    assert (added["first_seen"], added["last_seen"], added["times_seen"]) == ("r0001", "r0001", 1)
    sighting = added["trail"]["sightings"][0]
    assert (sighting["run"], sighting["at"]) == ("r0001", CRAWLED)
    assert (sighting["read_from"], sighting["estimated"]) == ("html", ["posted_at"])
    assert [(e["run"], e["raw_page"], e["added"]) for e in added["trail"]["rereads"]] == [
        ("r0002", page_b, True)
    ]


def test_a_second_reread_changes_nothing(store):
    crawl(store, (A, job_page("Data Engineer", block=BLOCK)))
    reread(store)
    before = list(store.ads.find())
    state, lines = reread(store)
    assert (state, lines[-1]) == (COMPLETE, "The batch is complete. Nothing changed.")
    assert list(store.ads.find()) == before


def test_the_newest_page_of_a_job_counts(store):
    crawl(store, (A, job_page("Data Engineer", "Germany")))
    run_id = store.start_run(LATER, "workingnomads")
    newer = job_page("Senior Data Engineer", "Poland", "Posted 2 weeks ago")
    store.save_html_page(run_id, "workingnomads", "job", {"url": A}, newer.encode(), LATER)
    reread(store)
    ad = store.ads.find_one()
    assert (ad["title"], ad["country"]) == ("Senior Data Engineer", "pl")
    assert (ad["first_seen"], ad["last_seen"], ad["times_seen"]) == ("r0001", "r0002", 2)
    # The newer page is too vague for a date. The first estimate stays.
    assert ad["posted_at"] == datetime(2026, 12, 4, 4, 0, tzinfo=UTC)
    changed = ad["trail"]["sightings"][1]["changed"]
    assert changed == {"country": "de", "title": "Data Engineer", "location": "Germany"}


def test_a_stored_ad_is_corrected_from_its_newest_page(store):
    crawl(store, (A, job_page("Data Engineer", "Germany")))
    reread(store)
    newer = job_page("Senior Data Engineer", "Poland")
    page_id, _ = store.save_html_page(
        "r0001", "workingnomads", "job", {"url": A}, newer.encode(), LATER
    )
    reread(store)
    ad = store.ads.find_one()
    assert (ad["title"], ad["country"], ad["times_seen"]) == ("Senior Data Engineer", "pl", 1)
    assert ad["trail"]["rereads"][1]["raw_page"] == page_id


def test_a_scan_read_twice_gives_one_ad_from_the_newest_reading(store):
    page = {"number": 1, "low_confidence": False}
    for text, low, at in (("Oude tekst.", False, CRAWLED), ("Nieuwe tekst.", True, LATER)):
        run_id = store.start_run(at, "scan")
        extra = {"language": "nld", "pages": [page | {"low_confidence": low}]}
        body = text.encode()
        name = "flyer-nld.jpg"
        store.save_file(run_id, "scan", name, "jpeg", body, FLYER.format(text=text), at, extra)
    store.save_file(run_id, "scan", "broken.jpg", "jpeg", b"x", None, LATER, {"pages": []})
    _, lines = reread(store)
    assert lines[5] == "scan              1      1        0      1"
    ad = store.ads.find_one()
    assert (ad["_id"], ad["snippet"], ad["country"]) == (
        "scan:flyer-nld.jpg",
        "Nieuwe tekst.",
        "nl",
    )
    assert (ad["first_seen"], ad["last_seen"], ad["times_seen"]) == ("r0001", "r0002", 2)
    sightings = ad["trail"]["sightings"]
    assert [sighting.get("low_confidence") for sighting in sightings] == [None, True]
    assert sightings[1]["changed"] == {"snippet": "Oude tekst."}


def test_a_reread_stopped_by_hand_is_partial_and_starts_over(store, monkeypatch):
    crawl(store, (A, job_page("Data Engineer")), (B, job_page("Sales Lead")))
    load, asked = store.page, []

    def stop_at_the_second(page_id):
        asked.append(page_id)
        if len(asked) == 2:
            raise KeyboardInterrupt
        return load(page_id)

    monkeypatch.setattr(store, "page", stop_at_the_second)
    state, lines = reread(store)
    assert state == PARTIAL
    assert lines[3:] == [
        "workingnomads     1      1        0      1",
        "",
        "The batch is partial. It was stopped by hand.",
        "The next run reread starts over.",
    ]
    assert store.runs.find_one({"_id": "r0002"})["state"] == PARTIAL
    monkeypatch.undo()
    state, lines = reread(store)
    assert (state, lines[3]) == (COMPLETE, "workingnomads     2      2        0      1")


def test_an_empty_store_has_nothing_to_reread(store):
    state, lines = reread(store)
    assert state is None
    assert lines == ["The store holds no job pages, documents or scans. Nothing was reread."]
    assert store.runs.count_documents({}) == 0

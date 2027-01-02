"""One ad's answer. The store tests follow hand-built ads from raw records to the answer."""

from datetime import UTC, datetime

import pytest

from conftest import adzuna_page, adzuna_result
from datapipeline.build_tables import Cleaner
from datapipeline.config import load_settings, mysql_settings
from datapipeline.runs import COMPLETE
from datapipeline.schema import AD_FIELDS
from datapipeline.tables import mysql
from datapipeline.trail import page_sha256
from datapipeline.web.ads import AdReader, Moved, NoAd, NotReady, ad_answer, changes
from test_web_app import clean_ad

FIRST = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
SECOND = datetime(2026, 12, 15, 8, 0, 7, tzinfo=UTC)
REQUEST = {"country": "de", "category": "it-jobs", "page": 1}
OLD_PLACE = {"display_name": "Hamburg", "area": ["Deutschland", "Hamburg"]}


def test_an_ad_has_every_field_even_when_its_empty():
    empty = dict.fromkeys(("place", "region", "pay_min", "pay_max", "posted_at", "url", "snippet"))
    answer = ad_answer(clean_ad(1, "Koch", **empty), {"r0002": "2020-02-01"})
    assert len(answer) == 21
    assert {name for name, value in answer.items() if value is None} == {
        *empty,
        "is_remote",
        "contract_type",
    }


def test_changes_use_the_names_of_the_tables():
    at = datetime(2020, 1, 1, 9, 5, tzinfo=UTC)
    old = {
        "salary_min": 1.5,
        "salary_max": None,
        "salary_is_estimate": True,
        "salary_period": "month",
        "location": "Hamburg",
        "area": ["Deutschland", "Hamburg", "Altona"],
        "title": "Koch",
        "posted_at": at,
    }
    assert changes(old) == {
        "pay_min": 1.5,
        "pay_max": None,
        "pay_is_estimate": True,
        "pay_period": "month",
        "place": "Hamburg",
        "region": "Hamburg",
        "title": "Koch",
        "posted_at": "2020-01-01T09:05:00Z",
    }
    assert changes({"area": None}) == {"region": None}


@pytest.fixture
def ads(store, tables, clean_ads):
    def open_tables():
        return mysql.CleanTables(mysql.connect(mysql_settings(load_settings())), prefix="test_")

    return AdReader(store, clean_ads, open_tables)


def sweep(store, at, results):
    run = store.start_run(at)
    page, sha, parsed = store.save_page(run, REQUEST, adzuna_page(results), at)
    store.record_ads(run, page, sha, REQUEST, parsed["results"], at)
    store.finish_run(run, COMPLETE, at)
    return sha


@pytest.mark.stores
def test_the_trail_of_a_merged_ad(store, tables, clean_ads, ads):
    text = "Wir suchen Hilfe bei SAP"
    before = adzuna_result(id="7", location=OLD_PLACE, salary_min=50000, description=text)
    later = {"created": "2026-11-29T09:12:00Z"}
    sha1 = sweep(store, FIRST, [adzuna_result(id="8", title="Data Engineer", **later), before])
    sha2 = sweep(store, SECOND, [adzuna_result(id="7", description=text)])
    assert Cleaner(store, tables, clean_ads, out=[].append).run()

    answer = ads.answer("adzuna:7")
    copies = answer.pop("copies")
    assert answer == {
        "id": "adzuna:7",
        "title": "Data Engineer",
        "company": "Beispiel GmbH",
        "place": "Berlin, Deutschland",
        "region": "Berlin",
        "country": "de",
        "category": "it-jobs",
        "pay_min": 55000.0,
        "pay_max": 70000.0,
        "currency": "EUR",
        "pay_period": "year",
        "pay_is_estimate": True,
        "is_remote": None,
        "contract_time": "full_time",
        "contract_type": "permanent",
        "posted_at": "2026-11-28T09:12:00Z",
        "snippet": text,
        "source": "adzuna",
        "url": "https://www.adzuna.de/details/4000000001",
        "newest": True,
        "last_seen": "2026-12-15",
        "skills": ["SAP"],
    }
    year = {"rule": "pay_year_range", "field": "pay_period", "before": None, "after": "year"}
    marker = {"rule": "title_gender_marker", "field": "title", "from_id": None}
    marker |= {"before": "Data Engineer (m/w/d)", "after": "Data Engineer"}
    plain = {"read_from": None, "estimated": []}
    first = {"run": "r0001", "at": "2026-12-01T08:00:00Z", "sha256": sha1, "changed": {}} | plain
    first["file"] = "adzuna/r0001/de/it-jobs/01.json"
    assert copies == [
        {
            "id": "adzuna:7",
            "kept": True,
            "merged_by": None,
            "steps": [marker, year | {"from_id": None}],
            "seen": [
                first,
                {
                    "run": "r0002",
                    "at": "2026-12-15T08:00:07Z",
                    "file": "adzuna/r0002/de/it-jobs/01.json",
                    "sha256": sha2,
                    "changed": {"place": "Hamburg", "region": "Hamburg", "pay_min": 50000},
                }
                | plain,
            ],
            "rereads": [],
        },
        {
            "id": "adzuna:8",
            "kept": False,
            "merged_by": "same_place",
            "steps": [year | {"from_id": None}],
            "seen": [first],
            "rereads": [],
        },
    ]


@pytest.mark.stores
def test_the_other_copies_come_from_the_oldest_to_the_newest(store, tables, clean_ads, ads):
    def copy(number, day):
        return adzuna_result(id=number, created=f"2026-11-{day}T09:12:00Z")

    first = [copy("9", "21"), copy("100", "20"), copy("12", "20"), copy("30", "19")]
    sweep(store, FIRST, first)
    sweep(store, SECOND, [copy("1", "10")])
    assert Cleaner(store, tables, clean_ads, out=[].append).run()
    copies = ads.answer("adzuna:30")["copies"]
    # The run comes first and the posting date second. The number breaks the tie.
    order = ["adzuna:30", "adzuna:12", "adzuna:100", "adzuna:9", "adzuna:1"]
    assert [one["id"] for one in copies] == order
    assert [one["kept"] for one in copies] == [True, False, False, False, False]


@pytest.mark.stores
def test_ids_without_a_clean_ad(store, tables, clean_ads, ads):
    nobody = {"company": None}
    results = [adzuna_result(id="1"), adzuna_result(id="2"), adzuna_result(id="3", **nobody)]
    results += [adzuna_result(id="4", title=""), adzuna_result(id="5", title="", **nobody)]
    sweep(store, FIRST, results)
    assert Cleaner(store, tables, clean_ads, out=[].append).run()
    with pytest.raises(Moved) as moved:
        ads.answer("adzuna:2")
    assert moved.value.ad_id == "adzuna:1"
    lines = {
        "adzuna:3": "adzuna:3 was dropped. It names no company.",
        "adzuna:4": "adzuna:4 was dropped. It has no title.",
        "adzuna:5": "adzuna:5 was dropped. It has no title and names no company.",
        "adzuna:99": "There is no ad adzuna:99.",
        "' OR 1=1": "There is no ad ' OR 1=1.",
    }
    for ad_id, line in lines.items():
        with pytest.raises(NoAd) as missing:
            ads.answer(ad_id)
        assert str(missing.value) == line


@pytest.mark.stores
def test_an_ad_that_only_mysql_has(store, tables, clean_ads, ads):
    """run clean swaps MySQL first and MongoDB right after."""
    sweep(store, FIRST, [adzuna_result(id="1"), adzuna_result(id="2", title="Koch")])
    assert Cleaner(store, tables, clean_ads, out=[].append).run()
    clean_ads.ads.delete_one({"_id": "adzuna:1"})
    with pytest.raises(NoAd) as missing:
        ads.answer("adzuna:1")
    assert str(missing.value) == "There is no ad adzuna:1."


@pytest.mark.stores
def test_the_file_of_a_document_and_of_a_job_page(store, tables, clean_ads, ads):
    run = store.start_run(FIRST, "document")
    file, sha = store.save_file(run, "document", "plan a.pdf", "pdf", b"%PDF", "text", FIRST)
    fields = store_fields("document", "plan a.pdf:1")
    store.record_ad(run, file, sha, {"file": "plan a.pdf", "posting": 1}, fields, FIRST)
    run = store.start_run(FIRST, "workingnomads")
    request = {"url": "https://example.org/jobs/cook-7"}
    page, _ = store.save_html_page(run, "workingnomads", "job", request, b"<h1>Cook</h1>", FIRST)
    fields = store_fields("workingnomads", "cook-7")
    store.record_ad(run, page, page_sha256(b"<h1>Cook</h1>"), request, fields, FIRST)
    assert Cleaner(store, tables, clean_ads, out=[].append).run()
    for ad_id, name in {
        "document:plan a.pdf:1": "document/r0001/plan a.pdf",
        "workingnomads:cook-7": "workingnomads/r0002/jobs/cook-7.html",
    }.items():
        ((seen,),) = [copy["seen"] for copy in ads.answer(ad_id)["copies"]]
        assert seen["file"] == name


def store_fields(source, source_id):
    """A raw ad's fields with a title and a company."""
    known = {"source": source, "source_id": source_id, "company": "Kantine Nord"}
    known |= {"title": f"Cook for a {source}"}
    return dict.fromkeys(AD_FIELDS) | {"category": "it-jobs", "country": "de"} | known


@pytest.mark.stores
def test_the_trail_says_how_a_page_was_read_and_what_a_reread_did(store, tables, clean_ads, ads):
    run = store.start_run(FIRST, "workingnomads")
    request = {"url": "https://example.org/jobs/cook-7"}
    page, sha = store.save_html_page(run, "workingnomads", "job", request, b"<h1>Cook</h1>", FIRST)
    html = {"read_from": "html", "estimated": ["posted_at"]}
    for number in (7, 8):
        fields = store_fields("workingnomads", f"cook-{number}") | {"title": f"Cook {number}"}
        store.record_ad(run, page, sha, request, fields, FIRST, read=html)
    again = store.start_run(SECOND, "reread")
    block = {"read_from": "block"}
    better = store_fields("workingnomads", "cook-7") | {"title": "Cook 7", "salary_min": 50000}
    assert store.correct_ad("workingnomads:cook-7", again, page, better, SECOND, read=block)
    store.note_added("workingnomads:cook-8", again, page, SECOND, html)
    assert Cleaner(store, tables, clean_ads, out=[].append).run()

    (kept,) = ads.answer("workingnomads:cook-7")["copies"]
    file = "workingnomads/r0001/jobs/cook-7.html"
    ((seen),) = kept["seen"]
    assert (seen["read_from"], seen["estimated"]) == ("html", ["posted_at"])
    look = {"run": "r0002", "at": "2026-12-15T08:00:07Z", "file": file}
    assert kept["rereads"] == [
        look | {"changed": {"pay_min": None}, "read_from": "block", "estimated": [], "added": False}
    ]
    (kept,) = ads.answer("workingnomads:cook-8")["copies"]
    assert kept["rereads"] == [look | {"changed": {}, "added": True} | html]


@pytest.mark.stores
def test_an_answer_needs_clean_ads(ads):
    with pytest.raises(NotReady) as problem:
        ads.answer("adzuna:1")
    assert str(problem.value) == "There are no clean ads yet. Run datapipeline run clean first."


@pytest.mark.stores
def test_every_answer_closes_its_connection(store, tables, clean_ads, ads):
    sweep(store, FIRST, [adzuna_result(id="1")])
    assert Cleaner(store, tables, clean_ads, out=[].append).run()
    opened, open_tables = [], ads.open_tables
    ads.open_tables = lambda: opened.append(open_tables()) or opened[-1]
    ads.answer("adzuna:1")
    with pytest.raises(NoAd):
        ads.answer("adzuna:99")
    assert [one.connection.open for one in opened] == [False, False]

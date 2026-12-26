"""clean.ads and its comparison with MySQL on hand-built ads."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from datapipeline.analytics.clean_ads import COLUMNS, ad_documents, differing
from datapipeline.build_tables import Cleaner
from test_clean_merge import ad, pay

ROW = dict.fromkeys(COLUMNS) | {"_id": "adzuna:1", "title": "Koch"}


def document(**fields):
    (found,) = ad_documents([tuple((ROW | fields).values())], [], [])
    return found


def test_a_row_from_either_store_gives_the_same_document():
    from_python = document(pay_min=12.55, is_remote=True, posted_at=datetime(2020, 1, 1, 9))
    from_mysql = document(pay_min=Decimal("12.55"), is_remote=1, posted_at=datetime(2020, 1, 1, 9))
    assert from_python == from_mysql
    assert from_mysql["posted_at"] == datetime(2020, 1, 1, 9, tzinfo=UTC)
    assert (type(from_mysql["pay_min"]), from_mysql["is_remote"]) == (float, True)
    assert document()["is_remote"] is None


def test_copies_are_counted_and_skills_sorted():
    row = tuple(ROW.values())
    skills = [("adzuna:1", "SAP"), ("adzuna:1", "Java"), ("adzuna:2", "Go")]
    (found,) = ad_documents([row], ["adzuna:1", "adzuna:1", "adzuna:2"], skills)
    assert (found["copies"], found["skills"]) == (2, ["Java", "SAP"])


def test_changed_and_missing_ads_both_differ():
    one, two = {"_id": "1", "title": "Koch"}, {"_id": "2", "title": "Koch"}
    assert differing([one, two], [two, one]) == 0
    assert differing([one], [one | {"title": "Bäcker"}]) == 1
    assert differing([one], [two]) == 2
    assert differing([one, two], []) == 2


ADS = [
    ad(1, title="Koch (m/w/d)", snippet="SAP und Java", lat=53.551086, **pay(12.55, 14.0)),
    ad(2, title="Koch"),
    ad(3, company=None),
    ad(4, title="Remote Bäcker", posted_at=datetime(2020, 1, 1, 9, 30, 0, 123000, tzinfo=UTC)),
]


class Raw:
    def all_ads(self):
        return ADS

    def last_complete_runs(self):
        return {}


@pytest.mark.stores
def test_run_clean_fills_both_stores_with_the_same_ads(tables, clean_ads):
    lines = []
    assert Cleaner(Raw(), tables, clean_ads, out=lines.append).run()
    assert lines[-2:] == ["clean.ads holds the same 2 ads.", "The clean tables are rebuilt."]
    first, second = clean_ads.ads.find().sort("_id")
    assert (first["title"], first["pay_min"], first["lat"]) == ("Koch", 12.55, 53.551086)
    assert (first["copies"], first["skills"]) == (2, ["Java", "SAP"])
    assert second["posted_at"] == datetime(2020, 1, 1, 9, 30, 0, 123000, tzinfo=UTC)
    assert list(first) == [*COLUMNS, "copies", "skills"]
    assert "country_1_category_1" in clean_ads.ads.index_information()


@pytest.mark.stores
def test_run_clean_stores_the_newest_run_and_link(tables, clean_ads, monkeypatch):
    first = ad(1, url="https://example.org/1")
    later = [
        ad(2, first="r0002", url="https://example.org/2"),
        ad(3, first="r0003", title="Bäcker", url="https://example.org/3"),
    ]
    monkeypatch.setattr(Raw, "all_ads", lambda self: [first, *later])
    monkeypatch.setattr(Raw, "last_complete_runs", lambda self: {"adzuna": "r0002"})
    assert Cleaner(Raw(), tables, clean_ads, out=[].append).run()
    found = [(a["_id"], a["newest_run"], a["url"][-1]) for a in clean_ads.ads.find().sort("_id")]
    assert found == [("adzuna:1", "r0002", "2"), ("adzuna:3", None, "3")]


@pytest.mark.stores
def test_a_second_rebuild_replaces_every_ad(tables, clean_ads):
    clean_ads.new.insert_one({"_id": "left behind"})
    for _ in range(2):
        assert Cleaner(Raw(), tables, clean_ads, out=[].append).run()
        found = list(clean_ads.ads.find().sort("_id"))
        assert [one["_id"] for one in found] == ["adzuna:1", "adzuna:4"]
    assert clean_ads.new.find_one() is None


@pytest.mark.stores
def test_more_decimals_than_mysql_keeps_are_no_difference(tables, clean_ads, monkeypatch):
    long = ad(1, lat=53.5510864, lon=9.9936819, **pay(30000.335, 40000.0))
    monkeypatch.setattr(Raw, "all_ads", lambda self: [long])
    assert Cleaner(Raw(), tables, clean_ads, out=[].append).run()


@pytest.mark.stores
def test_a_difference_keeps_the_old_ads_in_both(tables, clean_ads, monkeypatch):
    assert Cleaner(Raw(), tables, clean_ads, out=[].append).run()
    fill = clean_ads.fill
    monkeypatch.setattr(clean_ads, "fill", lambda ads: fill(ads)[1:])
    monkeypatch.setattr(Raw, "all_ads", lambda self: [ad(8), ad(9, title="Koch")])
    lines = []
    assert not Cleaner(Raw(), tables, clean_ads, out=lines.append).run()
    assert lines[-1] == "clean.ads and MySQL differ in 1 ad. The clean tables stay as they were."
    assert {one["_id"] for one in clean_ads.ads.find()} == {"adzuna:1", "adzuna:4"}
    assert clean_ads.new.find_one() is None
    with tables.connection.cursor() as cursor:
        cursor.execute("SELECT id FROM test_ads ORDER BY id")
        assert cursor.fetchall() == (("adzuna:1",), ("adzuna:4",))

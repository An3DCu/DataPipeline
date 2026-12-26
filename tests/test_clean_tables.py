"""The clean tables in the Compose MySQL. Their names start with test_ here."""

import threading
from datetime import UTC, datetime
from decimal import Decimal

import pymysql
import pytest

from datapipeline.build_tables import Cleaner
from datapipeline.clean.merge import merge
from datapipeline.config import load_settings, mysql_settings
from datapipeline.tables import mysql
from datapipeline.tables.schema import TABLES, table_rows
from test_clean_merge import ad, board, pay

pytestmark = pytest.mark.stores

ADS = [
    ad(1, title="Koch (m/w/d)", snippet="Java 🍲", lat=53.551086, lon=9.993682, **pay(12.55, 14.0)),
    ad(2, title="Koch", contract_time="full_time"),
    ad(3, company=None),
    board(4, title="Remote Bäcker", posted_at=datetime(2020, 1, 1, 9, 30, 0, 123000, tzinfo=UTC)),
]


def query(tables, statement, *values):
    tables.connection.commit()
    with tables.connection.cursor() as cursor:
        cursor.execute(statement, values or None)
        return list(cursor.fetchall())


def names(tables):
    return {name for (name,) in query(tables, "SHOW TABLES LIKE %s", "test\\_%")}


def dump(tables):
    """Every row of every table in the order of its key."""
    return {
        table: sorted(query(tables, f"TABLE test_{table}"), key=lambda row: row[:2])
        for table in TABLES
    }


def rebuild(tables, ads=ADS):
    tables.rebuild(table_rows(*merge(ads)))


ALL = {f"test_{table}" for table in TABLES}


def test_every_row_arrives_with_its_values(tables):
    rebuild(tables)
    assert names(tables) == ALL
    found = dump(tables)
    first, second = found["ads"]
    assert first[:4] == ("adzuna:1", "Koch", "Nordlicht Kantine", "Hamburg")
    assert (first[7], first[8]) == (Decimal("12.55"), Decimal("14.00"))
    assert (first[16], first[17]) == (Decimal("53.551086"), Decimal("9.993682"))
    assert first[18] == "Java 🍲"
    assert (second[12], second[15]) == (1, datetime(2020, 1, 1, 9, 30, 0, 123000))
    assert found["ad_copies"][1] == (
        *("adzuna:2", "adzuna:1", "adzuna", "r0001", "r0001"),
        *(None, None, 0, "same_place"),
    )
    assert found["ad_skills"] == [("adzuna:1", "Java", "software", "adzuna:1", "snippet", "Java")]
    assert found["dropped_ads"] == [("adzuna:3", "adzuna", "no_company")]


def test_an_ad_can_be_followed_from_its_raw_record_to_its_clean_row(store, tables, clean_ads):
    store.ads.insert_many([dict(one) for one in ADS])
    assert Cleaner(store, tables, clean_ads, out=[].append).run()
    raw = store.ads.find_one({"_id": "adzuna:2"})
    ((ad_id, reason),) = query(
        tables, "SELECT ad_id, merged_by FROM test_ad_copies WHERE raw_id = %s", raw["_id"]
    )
    assert (ad_id, reason) == ("adzuna:1", "same_place")
    assert query(tables, "SELECT title, contract_time FROM test_ads WHERE id = %s", ad_id) == [
        ("Koch", "full_time")
    ]
    steps = "SELECT rule, before_value, from_id FROM test_ad_steps WHERE raw_id = %s ORDER BY step"
    assert query(tables, steps, ad_id) == [
        ("title_gender_marker", "Koch (m/w/d)", None),
        ("fill_gap", None, "adzuna:2"),
    ]
    assert [one["title"] for one in store.ads.find().sort("_id")] == [a["title"] for a in ADS]


def test_a_second_rebuild_gives_the_same_tables(tables):
    rebuild(tables)
    before = dump(tables)
    rebuild(tables, ADS[::-1])
    assert dump(tables) == before
    assert names(tables) == ALL


def test_a_rebuild_replaces_every_old_row(tables):
    rebuild(tables)
    rebuild(tables, [ad(9)])
    assert [row[0] for row in dump(tables)["ads"]] == ["adzuna:9"]
    assert dump(tables)["dropped_ads"] == []


def test_a_rebuild_that_fails_leaves_the_old_tables(tables, clean_ads):
    rebuild(tables)
    before = dump(tables)
    lines = []

    class Raw:
        def all_ads(self):
            return [ad(8), ad(9, location="x" * 256)]

        def last_complete_runs(self):
            return {}

    assert not Cleaner(Raw(), tables, clean_ads, out=lines.append).run()
    assert lines[-1] == (
        "MySQL stopped the rebuild with error 1406. The clean tables stay as they were."
    )
    assert dump(tables) == before
    # The next one clears what the failed one left behind.
    rebuild(tables, [ad(7)])
    assert names(tables) == ALL


def test_stopping_by_hand_leaves_the_old_tables(tables, monkeypatch):
    rebuild(tables)
    before = dump(tables)

    def stop(cursor):
        raise KeyboardInterrupt

    monkeypatch.setattr(tables, "_swap", stop)
    with pytest.raises(KeyboardInterrupt):
        rebuild(tables, [ad(9)])
    monkeypatch.undo()
    assert dump(tables) == before
    rebuild(tables, [ad(9)])
    assert names(tables) == ALL


def test_the_new_rows_can_stop_the_swap(tables):
    rebuild(tables)
    before, seen = dump(tables), []

    def refuse(new):
        seen.append((new.ads[0][0], new.copies, new.skills))
        raise ValueError

    with pytest.raises(ValueError):
        tables.rebuild(table_rows(*merge([ad(9, snippet="Java")])), refuse)
    assert seen == [("adzuna:9", ["adzuna:9"], [("adzuna:9", "Java")])]
    assert dump(tables) == before


def test_stopping_by_hand_after_the_swap_still_counts_as_rebuilt(tables, monkeypatch):
    rebuild(tables)
    swap = tables._swap

    def swap_then_stop(cursor):
        swap(cursor)
        monkeypatch.setattr(tables, "_drop", stop)
        monkeypatch.setattr(tables, "_release", stop)

    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(tables, "_swap", swap_then_stop)
    rebuild(tables, [ad(9)])
    monkeypatch.undo()
    assert [row[0] for row in dump(tables)["ads"]] == ["adzuna:9"]


def test_an_old_table_that_could_not_be_dropped_goes_next_time(tables, monkeypatch):
    rebuild(tables)
    drop, calls = tables._drop, []

    def fail_at_the_end(cursor, suffix):
        calls.append(suffix)
        if len(calls) == 3:
            raise pymysql.OperationalError(1205, "made up")
        drop(cursor, suffix)

    monkeypatch.setattr(tables, "_drop", fail_at_the_end)
    rebuild(tables, [ad(9)])
    monkeypatch.undo()
    assert [row[0] for row in dump(tables)["ads"]] == ["adzuna:9"]
    assert "test_ads_old" in names(tables)
    rebuild(tables)
    assert names(tables) == ALL


def test_two_rebuilds_never_run_at_once(tables):
    other = mysql.CleanTables(mysql.connect(mysql_settings(load_settings())), prefix="test_")
    held, done = threading.Event(), threading.Event()
    fill = other._fill

    def wait(cursor, table, rows):
        held.set()
        done.wait(10)
        fill(cursor, table, rows)

    other._fill = wait
    thread = threading.Thread(target=rebuild, args=(other,))
    thread.start()
    held.wait(10)
    with pytest.raises(mysql.AlreadyRunning):
        rebuild(tables, [ad(9)])
    done.set()
    thread.join()
    other.connection.close()
    assert [row[0] for row in dump(tables)["ads"]] == ["adzuna:1", "workingnomads:4"]
    rebuild(tables, [ad(9)])


def test_mysql_refuses_a_row_that_points_nowhere(tables):
    rows = table_rows(*merge(ADS))
    rows["ad_copies"].append(("adzuna:5", "adzuna:missing", *rows["ad_copies"][0][2:]))
    with pytest.raises(pymysql.IntegrityError) as problem:
        tables.rebuild(rows)
    assert problem.value.args[0] == 1452


def test_the_links_still_hold_after_two_swaps(tables):
    rebuild(tables)
    rebuild(tables)
    links = """
        SELECT TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME
        FROM information_schema.KEY_COLUMN_USAGE
        WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL
        AND TABLE_NAME LIKE 'test\\_%'
    """
    assert set(query(tables, links)) == {
        ("test_ad_copies", "ad_id", "test_ads"),
        ("test_ad_skills", "ad_id", "test_ads"),
        ("test_ad_skills", "raw_id", "test_ad_copies"),
    }


@pytest.mark.parametrize("other", ["koch", "Köch", "KOCH"])
def test_text_is_compared_with_case_and_accents(tables, other):
    rebuild(tables)
    assert query(tables, "SELECT id FROM test_ads WHERE title = %s", other) == []
    assert query(tables, "SELECT id FROM test_ads WHERE title = 'Koch'") == [("adzuna:1",)]

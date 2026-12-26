"""The rows of the clean tables from hand-built ads."""

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from datapipeline.clean.merge import merge
from datapipeline.tables.schema import AD_COLUMNS, TABLES, as_text, region, table_rows
from test_clean_merge import COUNTRY, ad, pay

NOON = datetime(2020, 1, 1, 12, 0, tzinfo=UTC)


def columns(table):
    """The names of a table's columns as its CREATE statement lists them."""
    return re.findall(r"^\s+([a-z_]+) [A-Z]", TABLES[table], re.M)


def rows(*ads):
    found = table_rows(*merge(ads))
    return {
        table: [dict(zip(columns(table), row, strict=True)) for row in found[table]]
        for table in found
    }


def test_the_ads_columns_match_the_statement():
    assert columns("ads") == ["id", *AD_COLUMNS, "first_run", "last_run", "newest_run"]


def test_a_raw_ad_ends_up_in_every_table_it_belongs_to():
    tables = rows(
        ad(
            1,
            last="r0003",
            title="Koch (m/w/d)",
            snippet="Java",
            posted_at=NOON,
            lat=53.5,
            lon=10.0,
        ),
        ad(2, first="r0002", title="Koch", url="https://example.org/2", contract_time="full_time"),
        ad(3, company=None, title="Bäcker (gn)"),
    )
    (clean,) = tables["ads"]
    expected = {
        "id": "adzuna:1",
        "title": "Koch",
        "company": "Nordlicht Kantine",
        "place": "Hamburg",
        "region": "Hamburg",
        "country": "de",
        "category": "it-jobs",
        "currency": "EUR",
        "pay_is_estimate": False,
        "contract_time": "full_time",
        "posted_at": datetime(2020, 1, 1, 12, 0),
        "lat": 53.5,
        "lon": 10.0,
        "snippet": "Java",
        "url": "https://example.org/2",
        "source": "adzuna",
        "first_run": "r0001",
        "last_run": "r0003",
        "newest_run": "r0003",
    }
    assert {name: value for name, value in clean.items() if value is not None} == expected
    copies = [(c["raw_id"], c["ad_id"], c["kept"], c["merged_by"]) for c in tables["ad_copies"]]
    assert copies == [
        ("adzuna:1", "adzuna:1", True, None),
        ("adzuna:2", "adzuna:1", False, "same_place"),
    ]
    assert [c["posted_at"] for c in tables["ad_copies"]] == [datetime(2020, 1, 1, 12, 0), None]
    assert [tuple(step.values()) for step in tables["ad_steps"]] == [
        ("adzuna:1", 1, "title_gender_marker", "title", "Koch (m/w/d)", "Koch", None),
        ("adzuna:1", 2, "fill_gap", "contract_time", None, "full_time", "adzuna:2"),
        ("adzuna:1", 3, "fill_gap", "url", None, "https://example.org/2", "adzuna:2"),
        ("adzuna:3", 1, "title_gender_marker", "title", "Bäcker (gn)", "Bäcker", None),
    ]
    assert [tuple(skill.values()) for skill in tables["ad_skills"]] == [
        ("adzuna:1", "Java", "software", "adzuna:1", "snippet", "Java")
    ]
    assert [tuple(drop.values()) for drop in tables["dropped_ads"]] == [
        ("adzuna:3", "adzuna", "no_company")
    ]


def test_pay_and_marks_become_text_in_the_steps():
    steps = rows(ad(1, title="Remote Koch", **pay(0.0, 30000.0)))["ad_steps"]
    assert [(s["field"], s["before_value"], s["after_value"]) for s in steps] == [
        ("pay_min", "0", None),
        ("pay_period", None, "year"),
        ("is_remote", None, "true"),
    ]


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (None, None),
        (True, "true"),
        (False, "false"),
        (30000.0, "30000"),
        (12.5, "12.5"),
        ("Koch", "Koch"),
        ("", ""),
        (NOON, "2020-01-01 12:00:00"),
        (NOON.astimezone(timezone(timedelta(hours=2))), "2020-01-01 12:00:00"),
    ],
)
def test_a_value_as_text(value, text):
    assert as_text(value) == text


def test_the_region_sits_under_the_country():
    assert region(["Deutschland", "Berlin", "Mitte"]) == "Berlin"
    assert region(["Deutschland"]) is None
    assert region(None) is None
    assert rows(ad(1, **COUNTRY))["ads"][0]["region"] is None


def test_values_are_rounded_to_what_mysql_keeps():
    (row,) = rows(ad(1, lat=53.5510864, lon=10.0, **pay(30000.333, 40000.0)))["ads"]
    assert (row["lat"], row["lon"]) == (53.551086, 10.0)
    assert (row["pay_min"], row["pay_max"]) == (30000.33, 40000.0)


def test_no_ads_give_five_empty_tables():
    assert table_rows([], []) == {name: [] for name in TABLES}

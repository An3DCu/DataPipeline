"""The numbers behind the charts. They are worked out by hand."""

import pytest

from datapipeline.web.charts import bars, grid, pay_chart, ticks


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (27000, 74000, [20000, 30000, 40000, 50000, 60000, 70000, 80000]),
        (34031, 56500, [30000, 35000, 40000, 45000, 50000, 55000, 60000]),
        (80000, 300000, [50000, 100000, 150000, 200000, 250000, 300000]),
        (30000, 30000, [30000, 30200]),
    ],
)
def test_the_scale_has_round_numbers(low, high, expected):
    assert ticks(low, high) == expected


def test_no_scale_is_too_long():
    for low in range(10000, 200000, 7300):
        for wide in (1, 37, 999, 4100, 48000, 333000):
            scale = ticks(low, low + wide)
            assert scale[0] <= low
            assert scale[-1] >= low + wide
            assert 2 <= len(scale) <= 8


def category(name, lower=None, middle=None, upper=None, paid=0):
    return {"category": name, "lower": lower, "middle": middle, "upper": upper, "paid": paid}


def test_the_pay_chart():
    found = pay_chart(
        [
            category("sales-jobs", 30000, 40000.4, 50000, 25),
            category("legal-jobs", paid=3),
            category("it-jobs", 40000, 60000, 70000, 1200),
        ]
    )
    # The scale runs from 30,000 to 70,000 in steps of 10,000.
    assert [(one["label"], one["at"]) for one in found["ticks"]] == [
        ("30,000", 0),
        ("40,000", 25),
        ("50,000", 50),
        ("60,000", 75),
        ("70,000", 100),
    ]
    first, second = found["rows"]
    assert first == {
        "name": "IT",
        "paid": 1200,
        "lower": "40,000",
        "middle": "60,000",
        "upper": "70,000",
        "start": 25,
        "width": 75,
        "dot": 75,
    }
    assert (second["name"], second["middle"]) == ("Sales", "40,000")
    assert (second["start"], second["width"], second["dot"]) == (0, 50, 25)
    assert found["hidden"] == ["Legal"]


def test_no_pay_gives_no_chart():
    assert pay_chart([category("it-jobs")]) is None


def test_bars_against_the_longest_one():
    assert bars([("SAP", 50), ("Java", 100), ("Git", 50)]) == [
        {"name": "Java", "amount": "100", "width": 84},
        {"name": "Git", "amount": "50", "width": 42},
        {"name": "SAP", "amount": "50", "width": 42},
    ]
    assert bars([]) == []


def country(code, every, **skills):
    found = [{"skill": name, "ads": ads} for name, ads in skills.items()]
    return {"country": code, "all": every, "skills": found}


def test_the_grid_counts_ads_in_a_thousand():
    rows = grid(
        [country("de", 2000, SAP=90, Java=10), country("at", 1000, SAP=5), country("fr", 0)]
    )
    # 90 of 2,000 are 45 in 1,000. That's the most. 5 in 1,000 are a ninth of it.
    assert rows == [
        {
            "name": "SAP",
            "cells": [
                {"text": "45", "shade": 9},
                {"text": "5", "shade": 1},
                {"text": "-", "shade": 0},
            ],
        },
        {
            "name": "Java",
            "cells": [
                {"text": "5", "shade": 1},
                {"text": "-", "shade": 0},
                {"text": "-", "shade": 0},
            ],
        },
    ]


def test_the_grid_has_the_ten_skills_with_the_most_ads():
    skills = {f"Skill {n:02}": 100 - n for n in range(12)}
    rows = grid([country("de", 1000, **skills), country("at", 1000, Last=500)])
    assert [row["name"] for row in rows] == ["Last", *(f"Skill {n:02}" for n in range(9))]
    assert grid([country("de", 5)]) == []

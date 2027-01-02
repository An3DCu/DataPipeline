"""The stations of hand-built trails."""

import re
from pathlib import Path

import pytest

from datapipeline.clean import merge, rules
from datapipeline.web.stations import ANY_FIELD, RULES, SAME, stations, summary


def look(run, at, **fields):
    base = {"run": run, "at": f"2026-12-{at:02}T08:00:00Z", "file": f"adzuna/{run}/de/01.json"}
    base |= {"changed": {}, "read_from": None, "estimated": []}
    return base | fields


def seen(run, at, **fields):
    return look(run, at, sha256="0123456789abcdef" * 4) | fields


def reread(run, at, **fields):
    return look(run, at, added=False) | fields


def copy(number, *looks, steps=(), rereads=(), merged_by=None, source="adzuna"):
    return {
        "id": f"{source}:{number}",
        "kept": merged_by is None,
        "merged_by": merged_by,
        "steps": list(steps),
        "seen": list(looks),
        "rereads": list(rereads),
    }


def step(rule, field="title", before=None, after=None, from_id=None):
    return {"rule": rule, "field": field, "before": before, "after": after, "from_id": from_id}


def line(*copies, currency="EUR"):
    return stations({"id": copies[0]["id"], "currency": currency, "copies": list(copies)})


def told(station):
    return station.title, *station.lines


MARKER = step("title_gender_marker", "title", "Koch (m/w/d)", "Koch")
YEAR = step("pay_year_range", "pay_period", None, "year")


def test_an_ad_that_was_seen_once():
    first, last = line(copy(1, seen("r0001", 3)))
    assert told(first) == ("Collected on 3 December 2026", "Run r0001.")
    assert first.notes == ["adzuna/r0001/de/01.json", "sha256 0123456789ab…"]
    assert (last.kind, *told(last)) == ("end", "The clean ad", "adzuna:1")
    assert (first.branch, last.branch) == ("", "")


def test_the_whole_way_of_a_merged_ad():
    place = {"place": "Hamburg-Nord", "region": "Hamburg"}
    found = line(
        copy(
            1,
            seen("r0001", 3),
            seen("r0016", 26, changed=place | {"pay_min": 40000.0}),
            steps=[
                MARKER,
                YEAR,
                step("fill_gap", "contract_time", None, "full_time", "adzuna:2"),
                step("newest_link", "url", "a", "b", "adzuna:3"),
            ],
        ),
        copy(2, seen("r0001", 3), steps=[MARKER, YEAR], merged_by="same_place"),
        copy(3, seen("r0016", 26), merged_by="same_text"),
    )
    assert [(one.kind, one.branch) for one in found] == [
        ("main", ""),
        ("main", ""),
        ("copy", "starts"),
        ("copy", "passes"),
        ("main", "passes"),
        ("main", "passes"),
        ("join", "ends"),
        ("main", ""),
        ("main", ""),
        ("end", ""),
    ]
    assert [told(one) for one in found[1:]] == [
        (
            "Seen again on 26 December 2026",
            "Run r0016.",
            "The place had been Hamburg-Nord.",
            "The lowest pay had been 40,000.",
        ),
        (
            "A copy came in on 3 December 2026",
            "adzuna:2 in run r0001.",
            "It went through title_gender_marker and pay_year_range.",
        ),
        ("A copy came in on 26 December 2026", "adzuna:3 in run r0016."),
        ("The title lost its marker", "“Koch (m/w/d)” became “Koch”."),
        ("The pay counts as a year's pay", "It lies between 10,000 and 500,000 EUR."),
        (
            "2 copies joined",
            "Title, company and place are the same.",
            "Title, company and text are the same.",
        ),
        ("The contract time was filled in", "It comes from adzuna:2."),
        ("The link is the newest one", "It comes from adzuna:3."),
        ("The clean ad", "adzuna:1"),
    ]
    assert found[4].notes == ["Rule title_gender_marker"]
    assert found[6].notes == ["Rules same_place and same_text"]


def test_one_copy_is_singular():
    found = line(copy(1, seen("r0001", 3)), copy(2, seen("r0001", 3), merged_by="other_source"))
    assert told(found[2]) == ("1 copy joined", "Title, company and country are the same.")
    assert found[2].notes == ["Rule other_source"]


def test_a_job_page_that_a_reread_added():
    page = seen("r0005", 6, read_from="html", estimated=["posted_at"])
    added = reread("r0015", 26, added=True, read_from="html")
    first, second, _ = line(copy("cook", page, rereads=[added], source="workingnomads"))
    assert told(first)[1:] == (
        "Run r0005.",
        "The page had no data block. Its text was read.",
        "The posting date was worked out from it.",
    )
    assert told(second) == (
        "Added on 26 December 2026",
        "Run r0015 read the stored page again and found this ad.",
    )
    assert second.notes == []


def test_a_scan_is_a_file():
    added = reread("r0015", 26, added=True)
    _, second, _ = line(copy("flyer", seen("r0003", 6), rereads=[added], source="scan"))
    assert second.lines == ["Run r0015 read the stored file again and found this ad."]


def test_a_reread_stands_where_it_happened():
    empty = ("pay_min", "pay_max", "currency", "pay_is_estimate", "pay_period")
    changed = dict.fromkeys(empty) | {"place": "USA", "country": "at"}
    between = reread("r0015", 20, changed=changed)
    found = line(copy(1, seen("r0005", 6), seen("r0016", 26), rereads=[between]))
    assert [one.title.split(" on ")[0] for one in found] == [
        "Collected",
        "Read again",
        "Seen again",
        "The clean ad",
    ]
    assert found[1].lines == [
        "Run r0015.",
        "The lowest pay, the highest pay, the currency and the pay period had been empty.",
        "The place had been USA.",
        "The country had been Austria.",
    ]


def test_what_happened_to_a_copy_before_it_joined():
    other = copy(
        2,
        seen("r0001", 3),
        seen("r0016", 26, changed={"title": "Chef"}),
        rereads=[reread("r0015", 20, changed={"pay_period": None})],
        merged_by="same_place",
    )
    assert line(copy(1, seen("r0001", 3)), other)[1].lines == [
        "adzuna:2 in run r0001.",
        "Seen again in run r0016.",
        "The title had been Chef.",
        "Read again in run r0015.",
        "The pay period had been empty.",
    ]


def test_a_copy_that_a_reread_added():
    html = {"read_from": "html", "estimated": ["posted_at"]}
    other = copy(
        "flyer",
        seen("r0003", 3, **html),
        seen("r0008", 4, **html),
        rereads=[reread("r0015", 20, added=True)],
        merged_by="same_place",
        source="scan",
    )
    read = ["The page had no data block. Its text was read."]
    read.append("The posting date was worked out from it.")
    assert line(copy(1, seen("r0001", 3)), other)[1].lines == [
        "scan:flyer in run r0003.",
        *read,
        "Seen again in run r0008.",
        *read,
        "Run r0015 read the stored file again and found this ad.",
    ]


def test_long_values_and_coordinates_arent_repeated():
    changed = {"snippet": "x" * 500, "url": "https://example.org", "lat": 1.5, "lon": 2.5}
    _, second, _ = line(copy(1, seen("r0001", 3), seen("r0016", 26, changed=changed)))
    assert second.lines[1:] == [
        "The text had been different.",
        "The link had been different.",
        "The coordinates had been different.",
    ]
    empty = {"lat": None, "lon": None}
    _, second, _ = line(copy(1, seen("r0001", 3), seen("r0016", 26, changed=empty)))
    assert second.lines[1:] == ["The coordinates had been empty."]


def test_fields_of_one_rule_share_a_station():
    taken = [
        step("fill_gap", name, None, "x", "adzuna:2")
        for name in ("pay_min", "pay_max", "currency", "pay_is_estimate")
    ]
    cleaned = [step("text_cleanup", "title", "K&ouml;ch", "Köch"), step("text_cleanup", "snippet")]
    other = copy(2, seen("r0001", 3), merged_by="same_place")
    found = line(copy(1, seen("r0001", 3), steps=[*cleaned, *taken]), other)
    assert told(found[2]) == (
        "The title and the text were cleaned up",
        "“K&ouml;ch” became “Köch”.",
    )
    assert told(found[4]) == (
        "The lowest pay, the highest pay and the currency were filled in",
        "It comes from adzuna:2.",
    )


def test_a_region_alone_is_still_named():
    steps = [step("fill_gap", "region", None, "x", "adzuna:2")]
    other = copy(2, seen("r0001", 3), merged_by="same_place")
    assert (
        line(copy(1, seen("r0001", 3), steps=steps), other)[-2].title == "The region was filled in"
    )


def test_gaps_filled_from_two_copies_are_two_stations():
    steps = [step("fill_gap", "place", None, "x", "adzuna:2")]
    steps.append(step("fill_gap", "lat", None, "1", "adzuna:3"))
    steps.append(step("fill_gap", "lon", None, "1", "adzuna:3"))
    others = [copy(n, seen("r0001", 3), merged_by="same_place") for n in (2, 3)]
    found = line(copy(1, seen("r0001", 3), steps=steps), *others)
    assert [told(one) for one in found[-3:-1]] == [
        ("The place was filled in", "It comes from adzuna:2."),
        ("The coordinates were filled in", "It comes from adzuna:3."),
    ]


@pytest.mark.parametrize(
    ("one", "expected"),
    [
        (
            step("category_table", "category", "Customer Success", "customer-services-jobs"),
            ("The category got Adzuna's name", "“Customer Success” became “Customer services”."),
        ),
        (
            step("category_table", "category", None, "other-general-jobs"),
            ("The category got Adzuna's name", "It had been empty."),
        ),
        (step("pay_zero", "pay_min", "0", None), ("The lowest pay of 0 was emptied",)),
        (
            step("remote_job_board", "is_remote", None, "true"),
            ("Working Nomads lists remote jobs only", "The ad counts as remote."),
        ),
        (step("remote_title", "is_remote", None, "true"), ("Its title says that it's remote",)),
    ],
)
def test_the_sentence_of_a_rule(one, expected):
    assert told(line(copy(1, seen("r0001", 3), steps=[one]))[1]) == expected


def test_every_rule_has_a_sentence():
    """The names come from the code that cleans and merges. Each one has to be there."""
    source = "".join(Path(one.__file__).read_text(encoding="utf-8") for one in (rules, merge))
    named = set(re.findall(r'(?:change|change_title|take)\(\s*"(\w+)"', source))
    assert named == {*RULES, *ANY_FIELD}
    assert all(f'"{rule}"' in source for rule in SAME)


def test_the_summary_counts_the_raw_ads():
    one, two = copy(1, seen("r0001", 3)), copy(2, seen("r0001", 3), merged_by="same_place")
    assert summary({"copies": [one]}) == "One raw ad became one clean ad."
    assert summary({"copies": [one, *[two] * 11]}) == "12 raw ads became one clean ad."

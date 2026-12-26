"""Merging and dropping on hand-built ads. The titles, companies and texts are made up."""

import copy
from datetime import UTC, datetime
from itertools import permutations

import pytest

from datapipeline.clean.merge import even, merge
from datapipeline.schema import AD_FIELDS

EARLY = datetime(2020, 1, 1, tzinfo=UTC)
LATE = datetime(2020, 3, 1, tzinfo=UTC)
HAMBURG = {"location": "Hamburg", "area": ["Deutschland", "Hamburg"]}
COUNTRY = {"location": "Deutschland", "area": ["Deutschland"]}
BOARD = {"source": "workingnomads", "location": "Anywhere", "country": None}


def ad(number, first="r0001", last=None, seen=None, **fields):
    """A raw ad. `seen` names the runs that saw it when they aren't only the first and last."""
    base = {
        "source": "adzuna",
        "country": "de",
        "category": "it-jobs",
        "title": "Suppenplaner",
        "company": "Nordlicht Kantine",
        "currency": "EUR",
        "salary_is_estimate": False,
        **HAMBURG,
    }
    fields = {field: None for field in AD_FIELDS} | base | fields
    fields["source_id"] = str(number)
    key = f"{fields['source']}:{number}"
    last = last or first
    runs = seen or dict.fromkeys((first, last))
    trail = {"sightings": [{"run": run} for run in runs]}
    return {"_id": key, "first_seen": first, "last_seen": last, "trail": trail, **fields}


def pay(low, high, **fields):
    return {"salary_min": low, "salary_max": high, **fields}


def merged(*ads):
    """The ids in each clean ad with the reason of each merged copy."""
    return [[(c.id.split(":")[1], c.merged_by) for c in clean.copies] for clean in merge(ads)[0]]


def apart(*ads):
    return all(len(job) == 1 for job in merged(*ads))


SAME_PLACE = [[("1", None), ("2", "same_place")]]
SAME_TEXT = [[("1", None), ("2", "same_text")]]
OTHER_SOURCE = [[("1", None), ("2", "other_source")]]


@pytest.mark.parametrize(
    "second",
    [
        {},
        {"title": "SUPPENPLANER (m/w/d)"},
        {"company": "nordlicht-kantine"},
        {"location": "Hamburg "},
        {"snippet": "Another text"},
        {"posted_at": LATE},
        {"category": "sales-jobs"},
    ],
)
def test_the_same_title_company_and_place_merge(second):
    second = {"posted_at": EARLY} | second
    assert merged(ad(1, posted_at=EARLY), ad(2, **second)) == SAME_PLACE


@pytest.mark.parametrize(
    "second",
    [
        {"title": "Suppenplaner Nacht"},
        {"company": "Nordlicht Kantine GmbH"},
        {"location": "Bremen", "area": ["Deutschland", "Bremen"]},
        {"country": "at"},
        {"title": "Süppenplaner"},
    ],
)
def test_one_difference_keeps_two_ads_apart(second):
    assert apart(ad(1, snippet="Soup"), ad(2, snippet="Soup", **second))


def test_plus_and_hash_count_in_a_title():
    assert apart(ad(1, title="Suppen C"), ad(2, title="Suppen C++"), ad(3, title="Suppen C#"))
    assert even("Suppen-Planer, C++ / C#") == "suppen planer c++ c#"
    assert even("under_score") == "under score"


def test_a_title_of_marks_only_never_matches():
    assert apart(ad(1, title="?!"), ad(2, title="?!"))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (pay(30000, 40000), pay(30000, 45000)),
        (pay(30000, 40000), pay(35000, 40000)),
        (pay(30000, 40000), pay(30000, None)),
        (pay(30000, 40000), pay(30000, 40000, currency="GBP")),
        (pay(20, 25, salary_period="hour"), pay(20, 25)),
    ],
)
def test_different_stated_pay_keeps_copies_apart(first, second):
    assert apart(ad(1, **first), ad(2, **second))


def test_equal_or_missing_pay_does_not():
    assert merged(ad(1, **pay(30000, 40000)), ad(2, **pay(30000, 40000))) == SAME_PLACE
    assert merged(ad(1, **pay(30000, 40000)), ad(2)) == SAME_PLACE


def test_an_estimate_is_not_a_stated_pay():
    guess = pay(50000, 50000, salary_is_estimate=True)
    assert merged(ad(1, **pay(30000, 40000)), ad(2, **guess)) == SAME_PLACE


def test_copies_without_pay_stay_alone_when_the_others_disagree():
    copies = ad(1, **pay(30000, 40000)), ad(2, **pay(50000, 60000)), ad(3), ad(4)
    assert apart(*copies)
    fifth = ad(5, **pay(50000, 60000))
    assert merged(*copies, fifth) == [
        [("1", None)],
        [("2", None), ("5", "same_place")],
        [("3", None)],
        [("4", None)],
    ]


@pytest.mark.parametrize(
    "place",
    [
        COUNTRY,
        {"location": "Somewhere", "area": ["Somewhere"]},
        {"location": "Deutschland", "area": None, "source": "document"},
        {"location": None, "area": None},
        BOARD,
        BOARD | {"location": "Germany", "country": "de"},
    ],
)
def test_without_a_town_the_text_has_to_match_too(place):
    soup = {"snippet": "We cook soup."}
    assert merged(ad(1, **place, **soup), ad(2, **place, **soup)) == SAME_TEXT
    assert merged(ad(1, **place, **soup), ad(2, **place, snippet="we cook soup")) == SAME_TEXT
    assert apart(ad(1, **place, **soup), ad(2, **place, snippet="We bake bread."))
    assert apart(ad(1, **place), ad(2, **place))
    assert apart(ad(1, **place, **soup, **pay(1, 2)), ad(2, **place, **soup, **pay(1, 3)))


def test_the_same_text_in_two_regions_stays_apart():
    soup = BOARD | {"snippet": "We cook soup."}
    assert apart(ad(1, **soup), ad(2, **soup | {"location": "EMEA"}))


def board(number, **fields):
    return ad(number, **{"source": "workingnomads", "location": "Germany", "area": None} | fields)


def test_two_sources_merge_on_title_company_and_country():
    assert merged(ad(1), board(2)) == OTHER_SOURCE
    assert merged(ad(1, **pay(30000, 40000)), board(2)) == OTHER_SOURCE
    assert merged(ad(1), ad(2, source="scan", location="Bremen, Deutschland")) == OTHER_SOURCE


@pytest.mark.parametrize(
    "second",
    [
        {"country": "at"},
        {"country": None},
        {"title": "Suppenplaner Nacht"},
        {"company": "Kanal Kantine"},
        pay(30000, 45000),
    ],
)
def test_two_sources_stay_apart_on_one_difference(second):
    assert apart(ad(1, **pay(30000, 40000)), board(2, **second))


def test_two_sources_without_a_country_never_merge():
    assert apart(ad(1, country=None), board(2, country=None))


def test_two_ads_on_either_side_block_the_merge():
    bremen = {"location": "Bremen", "area": ["Deutschland", "Bremen"]}
    assert apart(ad(1), ad(2, **bremen), board(3))
    assert apart(ad(1), board(2), board(3, location="EMEA"))
    # Only one of the two has the board's pay. Both still count.
    assert apart(ad(1, **pay(1, 2)), ad(2, **pay(1, 3)), board(3, **pay(1, 3)))


def test_a_third_source_joins_unless_it_has_two_ads():
    scan = {"source": "scan", "location": "Bremen, Deutschland"}
    three = [[("1", None), ("2", "other_source"), ("3", "other_source")]]
    assert merged(ad(1), board(2), ad(3, **scan)) == three
    munich = scan | {"location": "München, Deutschland"}
    two_scans = merged(ad(1), board(2), ad(3, **scan), ad(4, **munich))
    assert two_scans == [[("1", None), ("2", "other_source")], [("3", None)], [("4", None)]]


def test_copies_merge_inside_a_source_first():
    found = merged(ad(1), ad(2), board(3, snippet="Soup"), board(4, snippet="Soup"))
    reasons = [None, "same_place", "other_source", "same_text"]
    assert found == [list(zip("1234", reasons, strict=True))]


def test_two_sources_copies_keep_one_order():
    late = ad(3, first="r0003", contract_time="part_time")
    (clean,), _ = merge([ad(1), board(2, first="r0002", contract_time="full_time"), late])
    assert [one.id for one in clean.copies] == ["adzuna:1", "workingnomads:2", "adzuna:3"]
    assert clean.ad["contract_time"] == "full_time"


@pytest.mark.parametrize(
    ("kept", "other"),
    [
        (ad(9, first="r0001", posted_at=LATE), ad(1, first="r0002", posted_at=EARLY)),
        (ad(9, first="r9999"), ad(1, first="r10000")),
        (ad(9, posted_at=EARLY), ad(1, posted_at=LATE)),
        (ad(9, posted_at=LATE), ad(1)),
        (ad(9), ad(10)),
        (ad(9, posted_at=EARLY), ad(10, posted_at=EARLY)),
    ],
)
def test_the_first_copy_is_kept(kept, other):
    (clean,), _ = merge([other, kept])
    assert clean.id == kept["_id"]
    assert clean.ad["posted_at"] == kept["posted_at"]


def test_the_last_run_is_the_latest_of_all_copies():
    (clean,), _ = merge([ad(1, "r0001", "r10000"), ad(2, "r0002", "r9999")])
    assert (clean.first_run, clean.last_run) == ("r0001", "r10000")


def filled(*ads):
    (clean,), _ = merge(ads)
    steps = [(s.rule, s.field, s.before, s.after, s.from_id) for s in clean.copies[0].steps]
    return clean.ad, [step for step in steps if step[-1]]


def test_a_gap_takes_the_next_copys_value_and_names_it():
    second = ad(2, contract_time="full_time")
    third = ad(3, contract_time="part_time", contract_type="permanent")
    clean, steps = filled(ad(1), second, third)
    assert (clean["contract_time"], clean["contract_type"]) == ("full_time", "permanent")
    assert steps == [
        ("fill_gap", "contract_time", None, "full_time", "adzuna:2"),
        ("fill_gap", "contract_type", None, "permanent", "adzuna:3"),
    ]


def test_a_value_the_kept_copy_has_stays():
    clean, steps = filled(ad(1, contract_time="full_time"), ad(2, contract_time="part_time"))
    assert (clean["contract_time"], steps) == ("full_time", [])


def test_coordinates_come_from_one_copy():
    clean, steps = filled(ad(1), ad(2, lat=53.5, lon=10.0))
    assert (clean["lat"], clean["lon"]) == (53.5, 10.0)
    assert [step[1] for step in steps] == ["lat", "lon"]
    clean, steps = filled(ad(1, lat=53.5), ad(2, lat=50.0, lon=10.0))
    assert (clean["lat"], clean["lon"], steps) == (53.5, None, [])


def test_pay_moves_as_one_piece():
    clean, steps = filled(ad(1), ad(2, **pay(30000, 40000)))
    assert [clean[f] for f in ("pay_min", "pay_max", "pay_period")] == [30000, 40000, "year"]
    assert steps == [
        ("fill_gap", "pay_min", None, 30000, "adzuna:2"),
        ("fill_gap", "pay_max", None, 40000, "adzuna:2"),
        ("fill_gap", "pay_period", None, "year", "adzuna:2"),
    ]


def test_a_filled_estimate_keeps_its_mark():
    clean, steps = filled(ad(1), ad(2, **pay(30000, 30000, salary_is_estimate=True)))
    assert (clean["pay_max"], clean["pay_is_estimate"]) == (30000, True)
    assert ("fill_gap", "pay_is_estimate", False, True, "adzuna:2") in steps


def test_a_stated_pay_replaces_an_estimate():
    guess = pay(50000, 50000, salary_is_estimate=True)
    clean, steps = filled(ad(1, **guess), ad(2), ad(3, **pay(30000, 40000)))
    assert (clean["pay_min"], clean["pay_max"], clean["pay_is_estimate"]) == (30000, 40000, False)
    assert steps == [
        ("stated_pay", "pay_min", 50000, 30000, "adzuna:3"),
        ("stated_pay", "pay_max", 50000, 40000, "adzuna:3"),
        ("stated_pay", "pay_is_estimate", True, False, "adzuna:3"),
    ]


def test_a_stated_pay_fills_a_gap_before_an_earlier_estimate():
    guess = pay(50000, 50000, salary_is_estimate=True)
    clean, steps = filled(ad(1), ad(2, **guess), ad(3, **pay(30000, 40000)))
    assert (clean["pay_min"], clean["pay_is_estimate"]) == (30000, False)
    assert {step[-1] for step in steps} == {"adzuna:3"}


def test_the_job_boards_remote_mark_fills_in():
    clean, steps = filled(ad(1), board(2))
    assert (clean["is_remote"], clean["place"]) == (True, "Hamburg")
    assert steps == [("fill_gap", "is_remote", None, True, "workingnomads:2")]


def test_fills_come_after_the_cleaning_steps():
    (clean,), _ = merge([ad(1, title="Suppenplaner (m/w/d)"), ad(2, contract_time="full_time")])
    kept, other = clean.copies
    assert [step.rule for step in kept.steps] == ["title_gender_marker", "fill_gap"]
    assert other.steps == ()


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"company": None}, "no_company"),
        ({"company": "  "}, "no_company"),
        ({"title": None}, "no_title"),
        ({"title": "(m/w/d)"}, "no_title"),
        ({"title": None, "company": None}, "no_title_no_company"),
    ],
)
def test_an_ad_without_a_title_or_a_company_is_dropped(fields, reason):
    ads, dropped = merge([ad(1), ad(2, contract_time="full_time", **fields)])
    assert [(clean.id, len(clean.copies)) for clean in ads] == [("adzuna:1", 1)]
    assert ads[0].ad["contract_time"] is None
    assert [(drop.copy.id, drop.reason) for drop in dropped] == [("adzuna:2", reason)]


def test_the_order_of_the_ads_makes_no_difference():
    ads = [
        ad(1, contract_time="full_time"),
        ad(2, first="r0002", contract_type="permanent"),
        ad(3, posted_at=EARLY, **pay(50000, 50000, salary_is_estimate=True)),
        board(4, snippet="Soup", **pay(30000, 40000)),
        board(5, company=None),
        ad(6, title="Suppen C++"),
    ]
    untouched = copy.deepcopy(ads)
    expected = merge(ads)
    assert [len(clean.copies) for clean in expected[0]] == [4, 1]
    assert all(merge(order) == expected for order in permutations(ads))
    assert ads == untouched


def test_no_ads_give_nothing():
    assert merge([]) == ([], [])

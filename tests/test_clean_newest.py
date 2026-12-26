"""The newest link and the newest run of a clean ad on hand-built copies of one job."""

from datetime import UTC, datetime
from itertools import permutations

import pytest

from datapipeline.clean.merge import merge
from test_clean_merge import ad, board

EARLY = datetime(2020, 1, 1, tzinfo=UTC)
LATE = datetime(2020, 3, 1, tzinfo=UTC)
SWEEP = {"adzuna": "r0002"}


def copy(number, *seen, build=ad, **fields):
    """A copy with a link of its own. `seen` names each run that saw it."""
    fields = {"url": f"https://example.org/{number}"} | fields
    return build(number, first=seen[0], last=seen[-1], seen=seen, **fields)


def link(*ads):
    """The clean ad's link and the steps that changed it."""
    (clean,), _ = merge(ads)
    steps = [s for s in clean.copies[0].steps if s.field == "url"]
    link = clean.ad["url"].removeprefix("https://example.org/")
    return link, [(s.rule, s.before[-1] if s.before else None, s.from_id) for s in steps]


def newest(*ads, runs=SWEEP):
    (clean,), _ = merge(ads, runs)
    return clean.newest_run


def test_the_link_comes_from_the_copy_seen_last():
    first, second = copy(1, "r0001"), copy(2, "r0002")
    assert link(first, second) == ("2", [("newest_link", "1", "adzuna:2")])


def test_the_first_copys_link_stays_when_the_last_run_saw_it():
    first, second = copy(1, "r0001", "r0002"), copy(2, "r0002", posted_at=LATE)
    assert link(first, second) == ("1", [])
    assert link(copy(1, "r0001"), copy(2, "r0001")) == ("1", [])


def test_an_older_copy_that_came_back_gives_its_link():
    first = copy(1, "r0001", posted_at=EARLY)
    second = copy(2, "r0001", "r0003", posted_at=LATE)
    third = copy(3, "r0002", posted_at=LATE)
    assert link(first, second, third)[0] == "2"


def test_runs_compare_as_numbers():
    assert link(copy(1, "r0001"), copy(2, "r9999"), copy(3, "r10000"))[0] == "3"


@pytest.mark.parametrize(
    ("dates", "expected"),
    [((EARLY, LATE), "10"), ((LATE, EARLY), "9"), ((LATE, LATE), "9"), ((None, EARLY), "10")],
)
def test_the_latest_date_and_then_the_lowest_id_break_a_tie(dates, expected):
    first = copy(1, "r0001")
    ties = [copy(n, "r0002", posted_at=at) for n, at in zip((9, 10), dates, strict=True)]
    for order in permutations([first, *ties]):
        assert link(*order)[0] == expected


def test_a_copy_without_a_link_is_passed_over():
    bare = copy(3, "r0003", url=None)
    assert link(copy(1, "r0001"), copy(2, "r0002"), bare)[0] == "2"
    assert link(copy(1, "r0001"), bare) == ("1", [])


def test_a_missing_link_is_filled_before_the_newest_one_is_taken():
    ads = copy(1, "r0001", url=None), copy(2, "r0002"), copy(3, "r0003")
    steps = [("fill_gap", None, "adzuna:2"), ("newest_link", "2", "adzuna:3")]
    assert link(*ads) == ("3", steps)


def test_another_sources_link_is_never_the_newest():
    assert link(copy(1, "r0001"), copy(2, "r0005", build=board)) == ("1", [])


def test_nothing_but_the_link_moves():
    first = copy(1, "r0001", posted_at=EARLY, category="sales-jobs", snippet="One text")
    second = copy(2, "r0002", posted_at=LATE, category="it-jobs", snippet="Another text")
    (alone,), _ = merge([first])
    (clean,), _ = merge([first, second])
    assert (clean.id, clean.first_run) == (alone.id, alone.first_run)
    assert clean.ad == {**alone.ad, "url": "https://example.org/2"}


def test_the_last_complete_run_marks_the_ads_it_saw():
    assert newest(copy(1, "r0001", "r0002")) == "r0002"
    assert newest(copy(1, "r0002")) == "r0002"
    assert newest(copy(1, "r0001")) is None


def test_one_copy_seen_by_that_run_is_enough():
    assert newest(copy(1, "r0001"), copy(2, "r0002")) == "r0002"


def test_an_unfinished_run_marks_nothing():
    # r0003 stopped early. The last complete run is still r0002.
    assert newest(copy(1, "r0003")) is None
    assert newest(copy(1, "r0001", "r0003")) is None
    assert newest(copy(1, "r0001", "r0002", "r0003")) == "r0002"


def test_each_source_has_its_own_last_run():
    runs = {"adzuna": "r0004", "workingnomads": "r0002"}
    assert newest(copy(1, "r0002", build=board), runs=runs) == "r0002"
    assert newest(copy(1, "r0002"), runs=runs) is None


@pytest.mark.parametrize("source", ["document", "scan"])
def test_documents_and_scans_are_always_newest(source):
    assert newest(copy(1, "r0001", "r0003", source=source)) == "r0003"


def test_the_latest_run_of_several_copies_is_named():
    files = copy(1, "r9999", source="scan"), copy(2, "r10000", source="scan")
    assert newest(*files) == newest(*reversed(files)) == "r10000"


def test_every_ad_is_newest_before_its_source_has_a_complete_run():
    assert newest(copy(1, "r0001"), runs={"workingnomads": "r0002"}) == "r0001"

"""The collector's pieces that need no database.

They are the table, the waits and what's left to fetch.
"""

from datapipeline.collect import (
    HEADER,
    Tally,
    remaining_requests,
    table_row,
    wait_before_retry,
)


def page(country, category, number):
    return {"country": country, "category": category, "page": number}


def test_the_table_lines_match_the_chosen_summary():
    # Every line here was typed by hand from the summary's design.
    assert HEADER == "country  calls    ads    new  seen again"
    assert table_row("de", Tally(62, 3100, 2941, 159)) == "de          62  3,100  2,941         159"
    assert table_row("at", Tally(62, 1812, 1812, 0)) == "at          62  1,812  1,812           0"
    assert table_row("all", Tally(496, 21430, 19880, 1550)) == (
        "all        496 21,430 19,880       1,550"
    )


def test_tallies_add_up():
    total = Tally()
    total.add(Tally(62, 3100, 2941, 159))
    total.add(Tally(62, 1812, 1812, 0))
    assert total == Tally(124, 4912, 4753, 159)


def test_the_waits_grow_5_10_20_40():
    assert [wait_before_retry(tries, None) for tries in (1, 2, 3, 4)] == [5, 10, 20, 40]


def test_a_longer_retry_after_wins_and_a_shorter_one_does_not():
    assert wait_before_retry(1, 30.0) == 30.0
    assert wait_before_retry(4, 30.0) == 40


def test_a_resumed_run_skips_the_pages_it_holds():
    plan = [page("de", "it-jobs", n) for n in (1, 2, 3)] + [page("at", "it-jobs", 1)]
    done = [(page("de", "it-jobs", 1), 50), (page("de", "it-jobs", 2), 50)]
    assert remaining_requests(plan, done) == [page("de", "it-jobs", 3), page("at", "it-jobs", 1)]


def test_a_short_page_a_run_holds_ends_its_category():
    plan = [page("de", "it-jobs", n) for n in (1, 2, 3)] + [page("de", "hr-jobs", 1)]
    done = [(page("de", "it-jobs", 1), 12)]
    assert remaining_requests(plan, done) == [page("de", "hr-jobs", 1)]


def test_a_new_run_needs_the_whole_plan():
    plan = [page("de", "it-jobs", 1), page("at", "it-jobs", 1)]
    assert remaining_requests(plan, []) == plan

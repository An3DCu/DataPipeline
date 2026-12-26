"""The clean stage's summary and its problem lines. Stand-ins replace both databases."""

import pymysql
import pytest
from pymongo.errors import AutoReconnect

from datapipeline.build_tables import Cleaner
from datapipeline.tables.mysql import AlreadyRunning, NewRows
from test_clean_merge import ad, board


class Raw:
    def __init__(self, *ads):
        self.ads = ads

    def all_ads(self):
        return list(self.ads)

    def last_complete_runs(self):
        return {}


class Tables:
    """Gives the rows back as MySQL would. `changed` spoils the first ad's title."""

    def __init__(self, problem=None, changed=False):
        self.problem = problem
        self.changed = changed
        self.rows = None

    def rebuild(self, rows, before_swap, after_swap):
        if self.problem:
            raise self.problem
        ads = [list(row) for row in rows["ads"]]
        if self.changed:
            ads[0][1] = "Another title"
        copies = [row[1] for row in rows["ad_copies"]]
        before_swap(NewRows(ads, copies, [row[:2] for row in rows["ad_skills"]]))
        self.rows = rows
        after_swap()


class Mongo:
    def __init__(self, fill=None, swap=None):
        self.problems = {"fill": fill, "swap": swap}
        self.ads = None

    def fill(self, ads):
        if self.problems["fill"]:
            raise self.problems["fill"]
        return ads

    def discard(self):
        pass

    def swap(self):
        if self.problems["swap"]:
            raise self.problems["swap"]
        self.ads = True


def run(raw, tables, mongo=None):
    lines = []
    return Cleaner(raw, tables, mongo or Mongo(), out=lines.append).run(), lines


def test_the_summary_counts_every_raw_ad_once():
    tables = Tables()
    ads = [ad(1, title="Koch (gn)", snippet="Java"), ad(2, title="Koch"), ad(3, company=None)]
    done, lines = run(Raw(*ads, board(4)), tables)
    assert done
    assert lines == [
        "Cleaning 4 ads from the raw store.",
        "",
        "source            raw  dropped  copies   clean",
        "adzuna              3        1       1       1",
        "workingnomads       1        0       0       1",
        "document            0        0       0       0",
        "scan                0        0       0       0",
        "all                 4        1       1       2",
        "",
        "table            rows",
        "ads                 2",
        "ad_copies           3",
        # The steps are the first ad's marker and the job board's remote mark.
        "ad_steps            2",
        "ad_skills           1",
        "dropped_ads         1",
        "",
        "clean.ads holds the same 2 ads.",
        "The clean tables are rebuilt.",
    ]
    assert [len(rows) for rows in tables.rows.values()] == [2, 3, 2, 1, 1]


def test_one_ad_is_singular():
    assert run(Raw(ad(1)), Tables())[1][0] == "Cleaning 1 ad from the raw store."


def test_an_empty_store_changes_nothing():
    tables = Tables()
    line = "The store holds no ads. The clean tables stay as they were."
    assert run(Raw(), tables) == (False, [line])
    assert tables.rows is None


@pytest.mark.parametrize(
    ("problem", "line"),
    [
        (AlreadyRunning(), "Another run clean is at work."),
        (pymysql.DataError(1406, "secret"), "MySQL stopped the rebuild with error 1406."),
        (KeyboardInterrupt(), "The rebuild was stopped by hand."),
    ],
)
def test_a_problem_says_that_nothing_changed(problem, line):
    done, lines = run(Raw(ad(1)), Tables(problem))
    assert not done
    assert lines[1:] == [f"{line} The clean tables stay as they were."]


def test_a_difference_between_the_stores_stops_the_swap():
    tables, mongo = Tables(changed=True), Mongo()
    done, lines = run(Raw(ad(1), ad(2, title="Koch")), tables, mongo)
    assert not done
    assert lines[1:] == ["clean.ads and MySQL differ in 1 ad. The clean tables stay as they were."]
    assert (tables.rows, mongo.ads) == (None, None)


def test_mongodb_failing_before_the_swap_changes_nothing():
    tables = Tables()
    done, lines = run(Raw(ad(1)), tables, Mongo(fill=AutoReconnect("made up")))
    assert not done
    assert lines[1:] == ["MongoDB stopped the rebuild. The clean tables stay as they were."]
    assert tables.rows is None


@pytest.mark.parametrize("problem", [AutoReconnect("made up"), KeyboardInterrupt()])
def test_a_failure_between_the_two_swaps_is_named(problem):
    done, lines = run(Raw(ad(1)), Tables(), Mongo(swap=problem))
    assert not done
    assert lines[1:] == [
        "MySQL has the new tables and clean.ads still holds the old ads. "
        "Run datapipeline run clean again."
    ]

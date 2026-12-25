"""The clean stage's summary and its problem lines. Stand-ins replace both databases."""

import pymysql
import pytest

from datapipeline.build_tables import Cleaner
from datapipeline.tables.mysql import AlreadyRunning
from test_clean_merge import ad, board


class Raw:
    def __init__(self, *ads):
        self.ads = ads

    def all_ads(self):
        return list(self.ads)


class Tables:
    def __init__(self, problem=None):
        self.problem = problem
        self.rows = None

    def rebuild(self, rows):
        if self.problem:
            raise self.problem
        self.rows = rows


def run(raw, tables):
    lines = []
    return Cleaner(raw, tables, out=lines.append).run(), lines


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

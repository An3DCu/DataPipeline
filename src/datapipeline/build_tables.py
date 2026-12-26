"""The clean stage. It rebuilds the clean tables and clean.ads from the raw ads.

Both stores are filled beside the old ads and compared. Only then do the new ads take over.
"""

from collections import Counter
from collections.abc import Callable

import pymysql
from pymongo.errors import PyMongoError

from datapipeline.analytics.clean_ads import CleanAds, ad_documents, differing
from datapipeline.clean.merge import CleanAd, Dropped, merge
from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.schema import SOURCE as ADZUNA
from datapipeline.sources import documents, ocr, workingnomads
from datapipeline.tables.mysql import AD_ID, AlreadyRunning, CleanTables, NewRows
from datapipeline.tables.schema import table_rows

SOURCES = (ADZUNA, workingnomads.SOURCE, documents.SOURCE, ocr.SOURCE)
HEADER = f"{'source':<13}{'raw':>8}{'dropped':>9}{'copies':>8}{'clean':>8}"
TABLES_HEADER = f"{'table':<13}{'rows':>8}"
UNCHANGED = "The clean tables stay as they were."


def source_row(name: str, dropped: int, copies: int, clean: int) -> str:
    raw = dropped + copies + clean
    return f"{name:<13}{raw:>8,}{dropped:>9,}{copies:>8,}{clean:>8,}"


class Differs(Exception):
    """The new clean.ads and the new tables don't hold the same ads."""

    def __init__(self, ads: int) -> None:
        self.ads = ads


class HalfSwapped(Exception):
    """MySQL has the new tables. MongoDB couldn't follow."""


class Cleaner:
    def __init__(
        self,
        store: RawStore,
        tables: CleanTables,
        clean_ads: CleanAds,
        *,
        out: Callable[[str], None] = print,
    ) -> None:
        self.store = store
        self.tables = tables
        self.clean_ads = clean_ads
        self.out = out

    def run(self) -> bool:
        """True once the new tables are in place."""
        raw_ads = self.store.all_ads()
        if not raw_ads:
            self.out(f"The store holds no ads. {UNCHANGED}")
            return False
        self.out(f"Cleaning {plural(len(raw_ads), 'ad', 'ads')} from the raw store.")
        try:
            ads, dropped = merge(raw_ads, self.store.last_complete_runs())
            rows = table_rows(ads, dropped)
            self.tables.rebuild(rows, self._compare(rows), self._follow)
        except AlreadyRunning:
            self.out(f"Another run clean is at work. {UNCHANGED}")
        except pymysql.MySQLError as problem:
            # The message can hold an ad's text. Only the number is shown.
            self.out(f"MySQL stopped the rebuild with error {problem.args[0]}. {UNCHANGED}")
        except PyMongoError:
            self.out(f"MongoDB stopped the rebuild. {UNCHANGED}")
        except Differs as found:
            differ = plural(found.ads, "ad", "ads")
            self.out(f"clean.ads and MySQL differ in {differ}. {UNCHANGED}")
        except HalfSwapped:
            self.out(
                "MySQL has the new tables and clean.ads still holds the old ads. "
                "Run datapipeline run clean again."
            )
        except KeyboardInterrupt:
            self.out(f"The rebuild was stopped by hand. {UNCHANGED}")
        else:
            self._summary(ads, dropped, rows)
            return True
        return False

    def _compare(self, rows: dict[str, list[tuple]]) -> Callable[[NewRows], None]:
        """Fills the new clean.ads and holds it against what MySQL gives back."""
        copies = [row[AD_ID] for row in rows["ad_copies"]]
        ads = ad_documents(rows["ads"], copies, [row[:2] for row in rows["ad_skills"]])

        def compare(new: NewRows) -> None:
            differ = differing(self.clean_ads.fill(ads), ad_documents(*new))
            if differ:
                self.clean_ads.discard()
                raise Differs(differ)

        return compare

    def _follow(self) -> None:
        try:
            self.clean_ads.swap()
        except (PyMongoError, KeyboardInterrupt) as problem:
            raise HalfSwapped from problem

    def _summary(
        self, ads: list[CleanAd], dropped: list[Dropped], rows: dict[str, list[tuple]]
    ) -> None:
        drops = Counter(drop.copy.ad["source"] for drop in dropped)
        copies = Counter(copy.ad["source"] for ad in ads for copy in ad.copies if copy.merged_by)
        clean = Counter(ad.ad["source"] for ad in ads)
        self.out("")
        self.out(HEADER)
        for name in SOURCES:
            self.out(source_row(name, drops[name], copies[name], clean[name]))
        self.out(source_row("all", drops.total(), copies.total(), clean.total()))
        self.out("")
        self.out(TABLES_HEADER)
        for table, found in rows.items():
            self.out(f"{table:<13}{len(found):>8,}")
        self.out("")
        self.out(f"clean.ads holds the same {plural(len(ads), 'ad', 'ads')}.")
        self.out("The clean tables are rebuilt.")

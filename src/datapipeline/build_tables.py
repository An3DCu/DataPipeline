"""The clean stage. It cleans the raw ads and rebuilds the clean tables. It prints the summary."""

from collections import Counter
from collections.abc import Callable

import pymysql

from datapipeline.clean.merge import CleanAd, Dropped, merge
from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.schema import SOURCE as ADZUNA
from datapipeline.sources import documents, ocr, workingnomads
from datapipeline.tables.mysql import AlreadyRunning, CleanTables
from datapipeline.tables.schema import table_rows

SOURCES = (ADZUNA, workingnomads.SOURCE, documents.SOURCE, ocr.SOURCE)
HEADER = f"{'source':<13}{'raw':>8}{'dropped':>9}{'copies':>8}{'clean':>8}"
TABLES_HEADER = f"{'table':<13}{'rows':>8}"
UNCHANGED = "The clean tables stay as they were."


def source_row(name: str, dropped: int, copies: int, clean: int) -> str:
    raw = dropped + copies + clean
    return f"{name:<13}{raw:>8,}{dropped:>9,}{copies:>8,}{clean:>8,}"


class Cleaner:
    def __init__(
        self, store: RawStore, tables: CleanTables, *, out: Callable[[str], None] = print
    ) -> None:
        self.store = store
        self.tables = tables
        self.out = out

    def run(self) -> bool:
        """True once the new tables are in place."""
        raw_ads = self.store.all_ads()
        if not raw_ads:
            self.out(f"The store holds no ads. {UNCHANGED}")
            return False
        self.out(f"Cleaning {plural(len(raw_ads), 'ad', 'ads')} from the raw store.")
        try:
            ads, dropped = merge(raw_ads)
            rows = table_rows(ads, dropped)
            self.tables.rebuild(rows)
        except AlreadyRunning:
            self.out(f"Another run clean is at work. {UNCHANGED}")
        except pymysql.MySQLError as problem:
            # The message can hold an ad's text. Only the number is shown.
            self.out(f"MySQL stopped the rebuild with error {problem.args[0]}. {UNCHANGED}")
        except KeyboardInterrupt:
            self.out(f"The rebuild was stopped by hand. {UNCHANGED}")
        else:
            self._summary(ads, dropped, rows)
            return True
        return False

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
        self.out("The clean tables are rebuilt.")

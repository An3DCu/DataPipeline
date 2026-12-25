"""Reads the store's job pages, documents and scans again. It prints the summary too.

No request goes to any site. Ads that come out different get the new values.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.schema import ad_id
from datapipeline.sources import documents, ocr, scan_ads, workingnomads

SOURCE = "reread"
HEADER = f"{'source':<13}{'read':>6}{'ads':>7}{'changed':>9}{'new':>7}"


@dataclass
class Given:
    """One ad a stored page or file gives. `read` says how it was read."""

    record: dict[str, Any]
    request: dict[str, Any]
    at: datetime
    fields: dict[str, Any]
    read: dict[str, Any] | None = None
    fill_only: tuple[str, ...] = ()


@dataclass
class Tally:
    read: int = 0
    ads: int = 0
    changed: int = 0
    new: int = 0

    def add(self, other: Tally) -> None:
        self.read += other.read
        self.ads += other.ads
        self.changed += other.changed
        self.new += other.new


def table_row(name: str, tally: Tally) -> str:
    return f"{name:<13}{tally.read:>6,}{tally.ads:>7,}{tally.changed:>9,}{tally.new:>7,}"


def ads_from_page(page: dict[str, Any]) -> Iterator[Given]:
    """The ad a stored job page gives. Its worked-out date counts back from the page's fetch."""
    path = page["request"]["url"].removeprefix(workingnomads.SITE)
    reading = workingnomads.read_job_page(page["body"], path, page["fetched_at"])
    if reading is not None:
        yield Given(
            page,
            page["request"],
            page["fetched_at"],
            reading.fields,
            reading.trail_fields(),
            reading.fill_only(),
        )


def ads_from_document(file: dict[str, Any]) -> Iterator[Given]:
    for number, posting in enumerate(documents.read(file["kind"], file["bytes"]).postings, 1):
        fields = documents.ad_from_posting(posting, file["name"], number)
        yield Given(file, {"file": file["name"], "posting": number}, file["read_at"], fields)


def ads_from_scan(file: dict[str, Any]) -> Iterator[Given]:
    """The ad a scan's stored text gives. Tesseract isn't run again."""
    fields = scan_ads.ad_from_text(file["text"], file["name"])
    if fields is not None:
        low = any(page["low_confidence"] for page in file["pages"])
        read = {"low_confidence": True} if low else None
        yield Given(file, {"file": file["name"]}, file["read_at"], fields, read)


class Rereader:
    def __init__(
        self,
        store: RawStore,
        *,
        out: Callable[[str], None] = print,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.out = out
        self.now = now or (lambda: datetime.now(UTC))

    def run(self) -> str | None:
        """Rereads each job page and file. None means the store holds nothing to reread."""
        kept = {
            workingnomads.SOURCE: self.store.job_page_ids(workingnomads.SOURCE),
            documents.SOURCE: self.store.file_ids(documents.SOURCE),
            ocr.SOURCE: self.store.file_ids(ocr.SOURCE),
        }
        if not any(kept.values()):
            self.out("The store holds no job pages, documents or scans. Nothing was reread.")
            return None
        run_id = self.store.start_run(self.now(), SOURCE)
        pages, files, scans = (len(ids) for ids in kept.values())
        self.out(
            f"Rereading run {run_id}: {plural(pages, 'job page', 'job pages')}, "
            f"{plural(files, 'document', 'documents')} and {plural(scans, 'scan', 'scans')} "
            "from the store."
        )
        self.out("")
        self.out(HEADER)
        total = Tally()
        for (source, ids), (load, read) in zip(kept.items(), self._readers(), strict=True):
            tally = Tally()
            try:
                for history in ids.values():
                    self._reread(run_id, [load(_id) for _id in history], read, tally)
            except KeyboardInterrupt:
                self.out(table_row(source, tally))
                self.out("")
                self.store.finish_run(run_id, PARTIAL, self.now())
                self.out("The batch is partial. It was stopped by hand.")
                self.out("The next run reread starts over.")
                return PARTIAL
            self.out(table_row(source, tally))
            total.add(tally)
        self.out(table_row("all", total))
        self.out("")
        self.store.finish_run(run_id, COMPLETE, self.now())
        same = total.changed == total.new == 0
        self.out("The batch is complete." + (" Nothing changed." if same else ""))
        return COMPLETE

    def _readers(self) -> list[tuple[Callable, Callable]]:
        return [
            (self.store.page, ads_from_page),
            (self.store.file, ads_from_document),
            (self.store.file, ads_from_scan),
        ]

    def _reread(
        self,
        run_id: str,
        history: list[dict[str, Any]],
        read: Callable[[dict[str, Any]], Iterator[Given]],
        tally: Tally,
    ) -> None:
        """Rereads the newest record. An ad the store lacks also gets its older sightings."""
        tally.read += 1
        newest = {ad_id(g.fields["source"], g.fields["source_id"]): g for g in read(history[-1])}
        missing = {key for key in newest if not self.store.has_ad(key)}
        for record in history if missing else []:
            for given in read(record):
                if ad_id(given.fields["source"], given.fields["source_id"]) in missing:
                    self.store.record_ad(
                        record["run"],
                        record["_id"],
                        record["sha256"],
                        given.request,
                        given.fields,
                        given.at,
                        read=given.read,
                        fill_only=given.fill_only,
                    )
        for key, given in newest.items():
            tally.ads += 1
            page_id = given.record["_id"]
            if key in missing:
                self.store.note_added(key, run_id, page_id, self.now(), given.read)
                tally.new += 1
            else:
                tally.changed += self.store.correct_ad(
                    key, run_id, page_id, given.fields, self.now(), given.read, given.fill_only
                )

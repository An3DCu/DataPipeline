"""Reads scanned job postings from a folder into the raw store. It prints the summary too."""

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.read_documents import MAX_FILE_MB
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import ocr, scan_ads

KIND_NAMES = "PNG, JPEG, TIFF or PDF"


@dataclass
class Row:
    name: str
    language: str
    pages: list[ocr.Page]
    ad: str


def shown_language(language: str) -> str:
    return "all six" if language == ocr.ALL_LANGUAGES else language


def table_lines(rows: list[Row]) -> list[str]:
    """The table. It has a header, a row per file and the total.

    A file's confidence is its lowest page. Long names widen the first column.
    """
    width = max([19, *(len(row.name) + 2 for row in rows)])
    lines = [f"{'file':<{width}}{'language':<10}{'pages':>5}{'words':>7}{'confidence':>12}  ad"]
    for row in rows:
        words = sum(page.words for page in row.pages)
        lowest = min(page.confidence for page in row.pages)
        lines.append(
            f"{row.name:<{width}}{shown_language(row.language):<10}"
            f"{len(row.pages):>5}{words:>7,}{lowest:>12.1f}  {row.ad}"
        )
    pages = sum(len(row.pages) for row in rows)
    words = sum(page.words for row in rows for page in row.pages)
    new, again = (sum(row.ad == kind for row in rows) for kind in ("new", "again"))
    lines.append(
        f"{'all':<{width}}{'':<10}{pages:>5}{words:>7,}{'':>12}  {new:,} new, {again:,} seen again"
    )
    return lines


def end_words(low: int, skipped: int, unreadable: int, too_big: int) -> str:
    """The counts a complete batch names. Each kind is left out when it's zero."""
    words = ["The batch is complete."]
    if low:
        words.append(f"{plural(low, 'page', 'pages')} had low confidence.")
    if skipped:
        counted = plural(skipped, "file was", "files were")
        words.append(f"{counted} skipped (not {KIND_NAMES}).")
    if unreadable:
        words.append(f"{plural(unreadable, 'file', 'files')} couldn't be read.")
    if too_big:
        words.append(f"{plural(too_big, 'file was', 'files were')} too big.")
    return " ".join(words)


def no_check(packs: set[str]) -> str | None:
    return None


def folder_problem(folder: Path, shown: str) -> str | None:
    """The words when the folder is missing or holds no scan. None when it holds one."""
    if not folder.is_dir():
        return f"{shown} doesn't exist. Nothing was read."
    if not any(path.is_file() and path.suffix.lower() in ocr.KINDS for path in folder.iterdir()):
        return f"{shown} has no {KIND_NAMES} files. Nothing was read."
    return None


def packs_of(files: Iterable[Path]) -> set[str]:
    """The language packs that the names of these scans ask for."""
    return {pack for path in files for pack in ocr.packs_for(ocr.language_for(path.name))}


class ScanReader:
    def __init__(
        self,
        store: RawStore,
        folder: Path,
        shown: str,
        reader: ocr.PageReader,
        *,
        ready: Callable[[set[str]], str | None] = no_check,
        out: Callable[[str], None] = print,
        err: Callable[[str], None] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """reader reads one page. ready gets the packs the files need.

        It returns the line that names what's missing. It returns None when Tesseract and
        every pack are in place.
        """
        self.store = store
        self.folder = folder
        self.shown = shown
        self.reader = reader
        self.ready = ready
        self.out = out
        self.err = err or (lambda line: print(line, file=sys.stderr))
        self.now = now or (lambda: datetime.now(UTC))

    def run(self) -> str | None:
        """Reads every scan in the folder. None means nothing was read."""
        problem = folder_problem(self.folder, self.shown)
        if problem is not None:
            self.out(problem)
            return None
        files = sorted(path for path in self.folder.iterdir() if path.is_file())
        readable = [path for path in files if path.suffix.lower() in ocr.KINDS]
        skipped = len(files) - len(readable)
        problem = self.ready(packs_of(readable))
        if problem is not None:
            self.err(problem)
            return None

        run_id = self.store.start_run(self.now(), ocr.SOURCE)
        self.out(f"Reading run {run_id}: {plural(len(readable), 'scan', 'scans')} in {self.shown}.")
        self.out("")

        rows: list[Row] = []
        unreadable: list[str] = []
        too_big: list[tuple[str, str]] = []
        current = ""
        try:
            for path in readable:
                current = path.name
                kind = ocr.KINDS[path.suffix.lower()]
                language = ocr.language_for(path.name)
                if path.stat().st_size > MAX_FILE_MB * 1024 * 1024:
                    too_big.append((path.name, f"is over {MAX_FILE_MB} MB"))
                    continue
                body = path.read_bytes()
                try:
                    pages = ocr.read(kind, body, language, self.reader)
                except ocr.TooBig as reason:
                    too_big.append((path.name, str(reason)))
                    continue
                except Exception:  # A broken file of any kind is kept and named. The batch goes on.
                    unreadable.append(path.name)
                    extra = {"language": language, "pages": []}
                    self.store.save_file(
                        run_id, ocr.SOURCE, path.name, kind, body, None, self.now(), extra
                    )
                    continue
                text = "\n\n".join(page.text for page in pages)
                extra = {"language": language, "pages": [page.as_dict() for page in pages]}
                at = self.now()
                file_id, sha = self.store.save_file(
                    run_id, ocr.SOURCE, path.name, kind, body, text, at, extra
                )
                fields = scan_ads.ad_from_text(text, path.name)
                ad = "none"
                if fields is not None:
                    low_page = any(page.low_confidence for page in pages)
                    read = {"low_confidence": True} if low_page else None
                    request = {"file": path.name}
                    outcome = self.store.record_ad(
                        run_id, file_id, sha, request, fields, at, read=read
                    )
                    ad = "new" if outcome == "new" else "again"
                rows.append(Row(path.name, language, pages, ad))
        except KeyboardInterrupt:
            self.store.finish_run(run_id, PARTIAL, self.now(), {"file": current})
            self.out(f"The batch is partial. It stopped at {current}.")
            self.out("It was stopped by hand.")
            self.out("The next run scans reads every file again.")
            return PARTIAL

        for line in table_lines(rows):
            self.out(line)
        self.out("")
        low = [(row.name, page) for row in rows for page in row.pages if page.low_confidence]
        for name, page in low:
            self.out(f"{name} page {page.number} has low confidence ({page.confidence:.1f}).")
        no_ad = [row.name for row in rows if row.ad == "none"]
        for name in no_ad:
            self.out(f"{name} gave no ad.")
        for name in unreadable:
            self.out(f"{name} couldn't be read.")
        for name, reason in too_big:
            self.out(f"{name} {reason}. It wasn't read.")
        if low or no_ad or unreadable or too_big:
            self.out("")
        self.store.finish_run(run_id, COMPLETE, self.now())
        self.out(end_words(len(low), skipped, len(unreadable), len(too_big)))
        return COMPLETE

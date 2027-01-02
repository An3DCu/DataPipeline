"""Reads job postings from a folder of documents into the raw store. It prints the summary too."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import documents

# MongoDB keeps a document up to 16 MB. A larger file is named and left unread.
MAX_FILE_MB = 15


@dataclass
class Tally:
    postings: int = 0
    new: int = 0
    seen_again: int = 0

    def add(self, other: Tally) -> None:
        self.postings += other.postings
        self.new += other.new
        self.seen_again += other.seen_again


def table_lines(rows: list[tuple[str, Tally]], total: Tally) -> list[str]:
    """The table. It has a header, a row per file and the total.

    Long names widen the first column.
    """
    width = max([32, *(len(name) + 2 for name, _ in rows)])
    lines = [f"{'file':<{width}}{'postings':>8}{'new':>7}{'seen again':>12}"]
    for name, tally in [*rows, ("all", total)]:
        lines.append(f"{name:<{width}}{tally.postings:>8,}{tally.new:>7,}{tally.seen_again:>12,}")
    return lines


def end_words(skipped: int, unreadable: int, too_big: int, formulas_failed: int) -> str:
    """The counts a complete batch names. Each kind is left out when it's zero."""
    words = ["The batch is complete."]
    if skipped:
        counted = plural(skipped, "file was", "files were")
        words.append(f"{counted} skipped (not PDF, DOCX or XLSX).")
    if unreadable:
        words.append(f"{plural(unreadable, 'file', 'files')} couldn't be read.")
    if too_big:
        words.append(f"{plural(too_big, 'file was', 'files were')} too big.")
    if formulas_failed:
        words.append(f"{plural(formulas_failed, 'formula', 'formulas')} couldn't be worked out.")
    return " ".join(words)


def folder_problem(folder: Path, shown: str) -> str | None:
    """The words when the folder is missing or holds no document. None when it holds one."""
    if not folder.is_dir():
        return f"{shown} doesn't exist. Nothing was read."
    if not any(
        path.is_file() and path.suffix.lower() in documents.KINDS for path in folder.iterdir()
    ):
        return f"{shown} has no PDF, DOCX or XLSX files. Nothing was read."
    return None


class DocumentReader:
    def __init__(
        self,
        store: RawStore,
        folder: Path,
        shown: str,
        *,
        out: Callable[[str], None] = print,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.folder = folder
        self.shown = shown
        self.out = out
        self.now = now or (lambda: datetime.now(UTC))

    def run(self) -> str | None:
        """Reads every document in the folder. None means nothing was read."""
        problem = folder_problem(self.folder, self.shown)
        if problem is not None:
            self.out(problem)
            return None
        files = sorted(path for path in self.folder.iterdir() if path.is_file())
        readable = [path for path in files if path.suffix.lower() in documents.KINDS]
        skipped = len(files) - len(readable)

        run_id = self.store.start_run(self.now(), documents.SOURCE)
        self.out(
            f"Reading run {run_id}: {plural(len(readable), 'document', 'documents')} "
            f"in {self.shown}."
        )
        self.out("")

        rows: list[tuple[str, Tally]] = []
        total = Tally()
        unreadable: list[str] = []
        too_big: list[str] = []
        formulas_failed = 0
        current = ""
        try:
            for path in readable:
                current = path.name
                kind = documents.KINDS[path.suffix.lower()]
                if path.stat().st_size > MAX_FILE_MB * 1024 * 1024:
                    too_big.append(path.name)
                    continue
                body = path.read_bytes()
                try:
                    document = documents.read(kind, body)
                except Exception:  # A broken file of any kind is kept and named. The batch goes on.
                    unreadable.append(path.name)
                    self.store.save_file(
                        run_id, documents.SOURCE, path.name, kind, body, None, self.now()
                    )
                    continue
                formulas_failed += document.formulas_failed
                at = self.now()
                file_id, sha = self.store.save_file(
                    run_id, documents.SOURCE, path.name, kind, body, document.text, at
                )
                tally = Tally()
                for number, posting in enumerate(document.postings, start=1):
                    fields = documents.ad_from_posting(posting, path.name, number)
                    request = {"file": path.name, "posting": number}
                    outcome = self.store.record_ad(run_id, file_id, sha, request, fields, at)
                    tally.postings += 1
                    if outcome == "new":
                        tally.new += 1
                    else:
                        tally.seen_again += 1
                rows.append((path.name, tally))
                total.add(tally)
        except KeyboardInterrupt:
            self.store.finish_run(run_id, PARTIAL, self.now(), {"file": current})
            self.out(f"The batch is partial. It stopped at {current}.")
            self.out("It was stopped by hand.")
            self.out("The next run documents reads every file again.")
            return PARTIAL

        for line in table_lines(rows, total):
            self.out(line)
        self.out("")
        for name in unreadable:
            self.out(f"{name} couldn't be read.")
        for name in too_big:
            self.out(f"{name} is over {MAX_FILE_MB} MB. It wasn't read.")
        if unreadable or too_big:
            self.out("")
        self.store.finish_run(run_id, COMPLETE, self.now())
        self.out(end_words(skipped, len(unreadable), len(too_big), formulas_failed))
        return COMPLETE

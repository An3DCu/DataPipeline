"""The archive stage. It copies the raw pages and files into the S3 store and checks each one."""

from collections.abc import Callable
from dataclasses import dataclass

from botocore.exceptions import BotoCoreError, ClientError

from datapipeline.collect import plural
from datapipeline.raw.files import SOURCES, count_files, raw_files
from datapipeline.raw.mongo import RawStore
from datapipeline.raw.s3 import Archive, WrongHash
from datapipeline.schema import SOURCE as ADZUNA
from datapipeline.sources import workingnomads

HEADER = f"{'source':<13}{'files':>8}{'sent':>7}{'there':>7}{'size':>10}"
PAGES = (f"{ADZUNA}/", f"{workingnomads.SOURCE}/")
NEXT_RUN = "The next run archive sends what's missing."


@dataclass
class Tally:
    files: int = 0
    sent: int = 0
    there: int = 0
    size: int = 0

    def add(self, other: Tally) -> None:
        self.files += other.files
        self.sent += other.sent
        self.there += other.there
        self.size += other.size


def table_row(name: str, tally: Tally) -> str:
    size = f"{tally.size / 1_000_000:,.1f} MB"
    return f"{name:<13}{tally.files:>8,}{tally.sent:>7,}{tally.there:>7,}{size:>10}"


def left_out_lines(names: list[str]) -> list[str]:
    """Names every file whose bytes no longer have the hash they were received with."""
    word = "page" if all(name.startswith(PAGES) for name in names) else "file"
    count = plural(len(names), word, f"{word}s")
    if len(names) == 1:
        first = f"{count} doesn't have its hash any more. It isn't in the archive."
    else:
        first = f"{count} don't have their hash any more. They aren't in the archive."
    return [first, *(f"  {name}" for name in names)]


class Archiver:
    def __init__(
        self, store: RawStore, archive: Archive, *, out: Callable[[str], None] = print
    ) -> None:
        self.store = store
        self.archive = archive
        self.out = out

    def run(self) -> bool:
        """True when every raw file is in the archive with its hash."""
        files = count_files(self.store)
        if not files:
            self.out("The store holds no pages or files. Nothing was archived.")
            return False
        self.out(f"Archiving {plural(files, 'file', 'files')} from the raw store.")
        try:
            return self._archive()
        except (ClientError, BotoCoreError, WrongHash) as problem:
            code = type(problem).__name__
            if isinstance(problem, ClientError):
                code = problem.response["Error"]["Code"]
            self.out(f"The archive stopped with error {code}. {NEXT_RUN}")
        except KeyboardInterrupt:
            self.out(f"The run was stopped by hand. {NEXT_RUN}")
        return False

    def _archive(self) -> bool:
        self.archive.open()
        self.out("")
        self.out(HEADER)
        total, left_out = Tally(), []
        for source in SOURCES:
            tally = Tally()
            for file in raw_files(self.store, source):
                tally.files += 1
                # A page can lose its hash in MongoDB after its good copy went into the archive.
                known = self.archive.holds(file.name, file.sha256)
                if not known and not file.has_its_hash():
                    left_out.append(file.name)
                    continue
                if known:
                    tally.there += 1
                else:
                    self.archive.send(file.name, file.body, file.sha256, file.details())
                    tally.sent += 1
                tally.size += len(file.body)
            self.out(table_row(source, tally))
            total.add(tally)
        self.out(table_row("all", total))
        self.out("")
        if left_out:
            for line in left_out_lines(sorted(left_out)):
                self.out(line)
            return False
        self.out("Every file was read back and has its hash.")
        self.out("The archive is complete.")
        return True

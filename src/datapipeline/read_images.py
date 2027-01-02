"""Reads the manifest's photos from media/images into the raw store. It prints the summary too."""

import hashlib
import io
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image

from datapipeline.collect import plural
from datapipeline.media import Entry
from datapipeline.raw.mongo import RawStore
from datapipeline.read_documents import MAX_FILE_MB
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import images
from datapipeline.sources.images import KIND_NAMES, SOURCE


@dataclass
class Row:
    name: str
    kind: str
    width: int
    height: int
    turned: bool
    seen: str


@dataclass
class Named:
    """The photos the summary names under the table. Each kind has its own list."""

    unreadable: list[str] = field(default_factory=list)
    not_listed: list[str] = field(default_factory=list)
    mismatched: list[str] = field(default_factory=list)
    too_big: list[tuple[str, str]] = field(default_factory=list)
    animated: list[str] = field(default_factory=list)
    copy_not_kept: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        return [
            *(f"{name} couldn't be read." for name in self.unreadable),
            *(f"{name} isn't in the manifest. It wasn't read." for name in self.not_listed),
            *(f"{name} doesn't match the manifest. It wasn't read." for name in self.mismatched),
            *(f"{name} {reason}. It wasn't read." for name, reason in self.too_big),
            *(f"{name} is animated. It wasn't read." for name in self.animated),
            *(f"{name}'s WebP copy is over 15 MB. It wasn't kept." for name in self.copy_not_kept),
        ]


def table_lines(rows: list[Row]) -> list[str]:
    """The table. It has a header, a row per photo and the total."""
    width = max([19, *(len(row.name) + 2 for row in rows)])
    lines = [f"{'file':<{width}}{'kind':<6}{'width':>5}  {'height':>6}  {'turned':<6}  seen"]
    for row in rows:
        turned = "yes" if row.turned else "no"
        size = f"{row.width:>5}  {row.height:>6}"
        lines.append(f"{row.name:<{width}}{row.kind:<6}{size}  {turned:<6}  {row.seen}")
    new = sum(row.seen == "new" for row in rows)
    again = len(rows) - new
    lines.append(f"{'all':<{width}}{new:,} new, {again:,} seen again")
    return lines


def end_words(skipped: int, named: Named) -> str:
    """The counts a complete batch names. Each kind is left out when it's zero."""
    words = ["The batch is complete."]
    if skipped:
        counted = plural(skipped, "file was", "files were")
        words.append(f"{counted} skipped (not {KIND_NAMES}).")
    counts = (
        (len(named.unreadable), "file", "files", "couldn't be read."),
        (len(named.not_listed), "file wasn't", "files weren't", "in the manifest."),
        (len(named.mismatched), "file", "files", "didn't match the manifest."),
        (len(named.too_big), "file was", "files were", "too big."),
        (len(named.animated), "file was", "files were", "animated."),
        (len(named.copy_not_kept), "WebP copy wasn't", "WebP copies weren't", "kept."),
    )
    for count, one, many, rest in counts:
        if count:
            words.append(f"{plural(count, one, many)} {rest}")
    return " ".join(words)


def names_in_words(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    return f"{', '.join(names[:-1])} and {names[-1]}"


def missing_line(missing: list[str], shown: str) -> str:
    """The words when listed photos aren't in the folder. The run doesn't start."""
    if len(missing) == 1:
        first = f"1 listed photo isn't in {shown}: {missing[0]}."
    else:
        first = f"{len(missing):,} listed photos aren't in {shown}: {names_in_words(missing)}."
    return f"{first}\nRun uv run python scripts/get_media.py --kind image first."


class ImageReader:
    def __init__(
        self,
        store: RawStore,
        folder: Path,
        shown: str,
        entries: Iterable[Entry],
        *,
        out: Callable[[str], None] = print,
        err: Callable[[str], None] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """entries is the manifest. Only its image entries are read."""
        self.store = store
        self.folder = folder
        self.shown = shown
        self.listed = {entry.name: entry for entry in entries if entry.kind == SOURCE}
        self.out = out
        self.err = err or (lambda line: print(line, file=sys.stderr))
        self.now = now or (lambda: datetime.now(UTC))

    def run(self) -> str | None:
        """Reads every listed photo. None means a listed photo was missing and nothing was read."""
        missing = sorted(name for name in self.listed if not (self.folder / name).is_file())
        if missing:
            self.err(missing_line(missing, self.shown))
            return None
        files = sorted(path for path in self.folder.iterdir() if path.is_file())
        photos = [path for path in files if path.suffix.lower() in images.KINDS]
        skipped = len(files) - len(photos)

        run_id = self.store.start_run(self.now(), SOURCE)
        listed_here = sum(path.name in self.listed for path in photos)
        count = plural(listed_here, "photo", "photos")
        self.out(f"Reading run {run_id}: {count} in {self.shown}.")
        self.out("")

        rows: list[Row] = []
        named = Named()
        current = ""
        try:
            for path in photos:
                current = path.name
                row = self._read(run_id, path, named)
                if row is not None:
                    rows.append(row)
        except KeyboardInterrupt:
            self.store.finish_run(run_id, PARTIAL, self.now(), {"file": current})
            self.out(f"The batch is partial. It stopped at {current}.")
            self.out("It was stopped by hand.")
            self.out("The next run images reads the photos it didn't finish.")
            return PARTIAL

        for line in table_lines(rows):
            self.out(line)
        self.out("")
        lines = named.lines()
        for line in lines:
            self.out(line)
        if lines:
            self.out("")
        self.store.finish_run(run_id, COMPLETE, self.now())
        self.out(end_words(skipped, named))
        return COMPLETE

    def _read(self, run_id: str, path: Path, named: Named) -> Row | None:
        """Reads one photo. It returns the photo's table row. None means the photo is only named."""
        entry = self.listed.get(path.name)
        if entry is None:
            named.not_listed.append(path.name)
            return None
        if path.stat().st_size > MAX_FILE_MB * 1024 * 1024:
            named.too_big.append((path.name, f"is over {MAX_FILE_MB} MB"))
            return None
        body = path.read_bytes()
        sha = hashlib.sha256(body).hexdigest()
        if sha != entry.sha256:
            named.mismatched.append(path.name)
            return None
        kind = images.KINDS[path.suffix.lower()]
        known = self.store.find_media_record(SOURCE, sha)
        if known is not None:
            self.store.add_sighting(known["_id"], run_id, self.now())
            return self._seen_again(path.name, kind, body, known, named)
        try:
            photo = images.read(kind, body)
        except images.Skip as reason:
            if str(reason) == "is animated":
                named.animated.append(path.name)
            else:
                named.too_big.append((path.name, str(reason)))
            return None
        except Exception:  # A broken photo is kept and named. The batch goes on.
            named.unreadable.append(path.name)
            record = self._record(run_id, entry, kind, body, sha)
            record["unreadable"] = True
            self.store.save_media_record(record)
            return None
        self._save(run_id, entry, kind, body, sha, photo)
        if photo.webp is None:
            named.copy_not_kept.append(path.name)
        return Row(path.name, kind, photo.width, photo.height, photo.turned, "new")

    def _seen_again(
        self, name: str, kind: str, body: bytes, known: dict[str, Any], named: Named
    ) -> Row | None:
        if known.get("unreadable"):
            named.unreadable.append(name)
            return None
        width, height = images.upright_size(Image.open(io.BytesIO(body)))
        return Row(name, kind, width, height, known["turned"], "again")

    def _record(
        self, run_id: str, entry: Entry, kind: str, body: bytes, sha: str
    ) -> dict[str, Any]:
        """The fields every photo's record has. Broken photos have them too."""
        at = self.now()
        return {
            "source": SOURCE,
            "run": run_id,
            "sightings": [{"run": run_id, "at": at}],
            "name": entry.name,
            "kind": kind,
            "size": len(body),
            "sha256": sha,
            "sha1": entry.sha1,
            "original": self.store.put_media(run_id, SOURCE, "original", entry.name, body),
            "manifest": entry.source(),
            "read_at": at,
        }

    def _save(
        self, run_id: str, entry: Entry, kind: str, body: bytes, sha: str, photo: images.Photo
    ) -> None:
        record = self._record(run_id, entry, kind, body, sha)
        stripped_sha = hashlib.sha256(photo.stripped).hexdigest()
        stripped_id = self.store.put_media(run_id, SOURCE, "stripped", entry.name, photo.stripped)
        webp = None
        if photo.webp is not None:
            webp = {
                "bytes": photo.webp,
                "size": len(photo.webp),
                "sha256": hashlib.sha256(photo.webp).hexdigest(),
                "quality": images.WEBP_QUALITY,
            }
        record.update(
            {
                "exif": photo.exif,
                "exif_left_out": photo.exif_left_out,
                "segments_dropped": photo.segments_dropped,
                "turned": photo.turned,
                "stripped": {
                    "file": stripped_id,
                    "size": len(photo.stripped),
                    "sha256": stripped_sha,
                },
                "thumbnail": {
                    "bytes": photo.thumbnail,
                    "width": photo.thumbnail_width,
                    "height": photo.thumbnail_height,
                    "format": "webp",
                    "quality": images.THUMBNAIL_QUALITY,
                },
                "webp": webp,
            }
        )
        record["read_at"] = record.pop("read_at")
        self.store.save_media_record(record)

"""Reads the manifest's audio files from media/audio into the raw store. It prints the summary too.

Each file's chunks go to raw.transcripts before its own record goes to raw.files. A file cut off
by Ctrl+C leaves nothing.
"""

import hashlib
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bson import ObjectId

from datapipeline.collect import plural
from datapipeline.media import Entry
from datapipeline.raw.mongo import RawStore
from datapipeline.read_images import names_in_words
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import audio
from datapipeline.sources.audio import KIND_NAMES, SOURCE


@dataclass
class Row:
    name: str
    kind: str
    seconds: float
    language: str
    probability: float
    chunks: int
    words: int
    seen: str


@dataclass
class Named:
    """The files the summary names under the table. Each kind has its own list."""

    uncertain: list[tuple[str, str, float]] = field(default_factory=list)
    no_speech: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    not_listed: list[str] = field(default_factory=list)
    mismatched: list[str] = field(default_factory=list)
    too_big: list[str] = field(default_factory=list)
    too_long: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        return [
            *(
                f"{name}'s language is uncertain ({code} {probability:.3f})."
                for name, code, probability in self.uncertain
            ),
            *(f"{name} had no speech." for name in self.no_speech),
            *(f"{name} couldn't be read." for name in self.unreadable),
            *(f"{name} isn't in the manifest. It wasn't read." for name in self.not_listed),
            *(f"{name} doesn't match the manifest. It wasn't read." for name in self.mismatched),
            *(f"{name} is over 200 MB. It wasn't read." for name in self.too_big),
            *(f"{name} is over 30 minutes. It wasn't read." for name in self.too_long),
        ]


def length(seconds: float) -> str:
    """Minutes and seconds. 682.27 seconds is 11:22."""
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def header(width: int) -> str:
    return (
        f"{'file':<{width}}{'kind':<6}{'length':>6}  {'language':<8}"
        f"  {'chunks':>6}  {'words':>5}  seen"
    )


def row_line(row: Row, width: int) -> str:
    language = f"{row.language} {row.probability:.3f}"
    return (
        f"{row.name:<{width}}{row.kind:<6}{length(row.seconds):>6}  {language:<8}"
        f"  {row.chunks:>6}  {row.words:>5,}  {row.seen}"
    )


def all_line(rows: list[Row], width: int) -> str:
    chunks = sum(row.chunks for row in rows)
    words = sum(row.words for row in rows)
    new = sum(row.seen == "new" for row in rows)
    blank = " " * (6 + 6 + 2 + 8)
    return (
        f"{'all':<{width}}{blank}  {chunks:>6}  {words:>5,}"
        f"  {new:,} new, {len(rows) - new:,} seen again"
    )


def end_words(skipped: int, named: Named) -> str:
    """The counts a complete batch names. Each kind is left out when it's zero."""
    words = ["The batch is complete."]
    if skipped:
        counted = plural(skipped, "file was", "files were")
        words.append(f"{counted} skipped (not {KIND_NAMES}).")
    counts = (
        (len(named.uncertain), "language was", "languages were", "uncertain."),
        (len(named.no_speech), "file", "files", "had no speech."),
        (len(named.unreadable), "file", "files", "couldn't be read."),
        (len(named.not_listed), "file wasn't", "files weren't", "in the manifest."),
        (len(named.mismatched), "file", "files", "didn't match the manifest."),
        (len(named.too_big), "file was", "files were", "too big."),
        (len(named.too_long), "file was", "files were", "too long."),
    )
    for count, one, many, rest in counts:
        if count:
            words.append(f"{plural(count, one, many)} {rest}")
    return " ".join(words)


def missing_line(missing: list[str], shown: str) -> str:
    """The words when listed audio files aren't in the folder. The run doesn't start."""
    if len(missing) == 1:
        first = f"1 listed audio file isn't in {shown}: {missing[0]}."
    else:
        first = f"{len(missing):,} listed audio files aren't in {shown}: {names_in_words(missing)}."
    return f"{first}\nRun uv run python scripts/get_media.py --kind audio first."


def model_problem(model: Path, entry: Entry, shown: str) -> str | None:
    """The words when the model is missing or changed. None when it matches the manifest."""
    fetch = "Run uv run python scripts/get_media.py --kind model first."
    if not model.is_file():
        return f"The whisper.cpp model isn't in models/: {entry.name}.\n{fetch}"
    if model.stat().st_size != entry.size or sha256_of(model) != entry.sha256:
        return f"{shown} doesn't match the manifest.\n{fetch}"
    return None


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def model_fields(entry: Entry) -> dict[str, str]:
    """The model a chunk names. Its commit is the part of the URL after /resolve/."""
    commit = entry.url.split("/resolve/", 1)[1].split("/", 1)[0]
    return {"file": entry.name, "commit": commit, "sha256": entry.sha256}


class AudioReader:
    def __init__(
        self,
        store: RawStore,
        folder: Path,
        shown: str,
        entries: Iterable[Entry],
        new_engine: Callable[[], audio.Engine],
        *,
        out: Callable[[str], None] = print,
        err: Callable[[str], None] | None = None,
        now: Callable[[], datetime] | None = None,
        ready: Callable[[], str | None] = lambda: None,
    ) -> None:
        """entries is the manifest. new_engine gives a fresh engine for each file.

        A loaded model's words depend on what it transcribed before. A fresh one doesn't.
        ready checks the model before a run.
        """
        entries = list(entries)
        self.store = store
        self.folder = folder
        self.shown = shown
        self.listed = {entry.name: entry for entry in entries if entry.kind == SOURCE}
        self.model = next(entry for entry in entries if entry.kind == "model")
        self.new_engine = new_engine
        self.out = out
        self.err = err or (lambda line: print(line, file=sys.stderr))
        self.now = now or (lambda: datetime.now(UTC))
        self.ready = ready

    def run(self) -> str | None:
        """Reads every listed audio file. None means the run didn't start."""
        problem = self.ready()
        if problem is not None:
            self.err(problem)
            return None
        missing = sorted(name for name in self.listed if not (self.folder / name).is_file())
        if missing:
            self.err(missing_line(missing, self.shown))
            return None
        files = sorted(path for path in self.folder.iterdir() if path.is_file())
        sounds = [path for path in files if path.suffix.lower() in audio.KINDS]
        skipped = len(files) - len(sounds)

        run_id = self.store.start_run(self.now(), SOURCE)
        listed_here = sum(path.name in self.listed for path in sounds)
        count = plural(listed_here, "audio file", "audio files")
        self.out(f"Reading run {run_id}: {count} in {self.shown}.")
        self.out("")
        width = max([19, *(len(path.name) + 2 for path in sounds)])
        self.out(header(width))

        rows: list[Row] = []
        named = Named()
        current = ""
        try:
            for path in sounds:
                current = path.name
                row = self._read(run_id, path, named)
                if row is not None:
                    rows.append(row)
                    self.out(row_line(row, width))
        except KeyboardInterrupt:
            self.store.finish_run(run_id, PARTIAL, self.now(), {"file": current})
            self.out("")
            self.out(f"The batch is partial. It stopped at {current}.")
            self.out("It was stopped by hand.")
            self.out("The next run audio reads the files it didn't finish.")
            return PARTIAL

        self.out(all_line(rows, width))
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
        """Reads one file. It returns the file's table row. None means the file is only named."""
        entry = self.listed.get(path.name)
        if entry is None:
            named.not_listed.append(path.name)
            return None
        if path.stat().st_size > audio.MAX_BYTES:
            named.too_big.append(path.name)
            return None
        body = path.read_bytes()
        sha = hashlib.sha256(body).hexdigest()
        if sha != entry.sha256:
            named.mismatched.append(path.name)
            return None
        kind = audio.KINDS[path.suffix.lower()]
        known = self.store.find_media_record(SOURCE, sha)
        if known is not None:
            self.store.add_sighting(known["_id"], run_id, self.now())
            return self._seen_again(path.name, kind, known, named)
        try:
            seconds = audio.duration(path)
            if seconds > audio.MAX_SECONDS:
                named.too_long.append(path.name)
                return None
            samples = audio.decode(path)
        except Exception:  # A file PyAV can't open is kept and named. The batch goes on.
            named.unreadable.append(path.name)
            record = self._record(run_id, entry, kind, body, sha, None)
            record["unreadable"] = True
            self.store.save_media_record(record)
            return None
        try:
            transcript = audio.transcribe(self.new_engine(), samples)
        except Exception:  # An engine error counts the file as unreadable. The batch goes on.
            named.unreadable.append(path.name)
            record = self._record(run_id, entry, kind, body, sha, round(seconds, 3))
            record["unreadable"] = True
            # Why the record holds no transcript. The field is written only then.
            record["transcript"] = "engine failed"
            record["read_at"] = record.pop("read_at")
            self.store.save_media_record(record)
            return None
        self._save(run_id, entry, kind, body, sha, seconds, transcript)
        language = transcript.language
        if language.uncertain:
            named.uncertain.append((path.name, language.code, language.probability))
        if not transcript.chunks:
            named.no_speech.append(path.name)
        return Row(
            path.name,
            kind,
            seconds,
            language.code,
            language.probability,
            len(transcript.chunks),
            transcript.word_count,
            "new",
        )

    def _seen_again(self, name: str, kind: str, known: dict[str, Any], named: Named) -> Row | None:
        if known.get("unreadable"):
            named.unreadable.append(name)
            return None
        chunks = self.store.chunks_of(known["_id"])
        if chunks:
            code, probability = chunks[0]["language"], chunks[0]["language_probability"]
        else:
            code, probability = known["language"], known["language_probability"]
        words = sum(len(chunk["words"]) for chunk in chunks)
        return Row(name, kind, known["duration"], code, probability, len(chunks), words, "again")

    def _record(
        self, run_id: str, entry: Entry, kind: str, body: bytes, sha: str, seconds: float | None
    ) -> dict[str, Any]:
        """The fields every audio file's record has. Broken files have them too."""
        at = self.now()
        return {
            "_id": ObjectId(),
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
            "duration": seconds,
            "read_at": at,
        }

    def _save(
        self,
        run_id: str,
        entry: Entry,
        kind: str,
        body: bytes,
        sha: str,
        seconds: float,
        transcript: audio.Transcript,
    ) -> None:
        record = self._record(run_id, entry, kind, body, sha, round(seconds, 3))
        language = transcript.language
        language_fields = {
            "language": language.code,
            "language_probability": round(language.probability, 3),
            "language_read_at": language.read_at,
            "language_uncertain": language.uncertain,
        }
        chunks = [
            {
                "source": SOURCE,
                "run": run_id,
                "file": record["_id"],
                "title": entry.title,
                "chunk": chunk.number,
                "start": round(chunk.start, 3),
                "end": round(chunk.end, 3),
                "text": chunk.text,
                "words": [word.as_dict() for word in chunk.words],
                "sound_tags": [tag.as_dict() for tag in chunk.tags],
                **language_fields,
                "model": model_fields(self.model),
                "settings": dict(audio.SETTINGS),
            }
            for chunk in transcript.chunks
        ]
        self.store.save_chunks(chunks)
        if not chunks:
            record.update(language_fields)
            record["sound_tags"] = [tag.as_dict() for tag in transcript.tags]
            record["read_at"] = record.pop("read_at")
        self.store.save_media_record(record)

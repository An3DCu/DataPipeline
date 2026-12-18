"""Reads the manifest's films from media/video into the raw store. It prints the summary too.

Each film's frames go to raw.frames and its chunks to raw.transcripts before its own record goes to
raw.files. A film cut off by Ctrl+C leaves nothing.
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
from datapipeline.read_audio import length, model_fields
from datapipeline.read_images import names_in_words
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import audio, video
from datapipeline.sources.video import KIND_NAMES, SOURCE

# Why a film's record holds no transcript. The field is written only then.
NO_TRACK = "no sound track"
TRACK_FAILED = "sound track failed"


@dataclass
class Row:
    name: str
    kind: str
    seconds: float
    frames: int
    language: str | None
    probability: float | None
    chunks: int
    words: int
    seen: str


@dataclass
class Named:
    """The films the summary names under the table. Each kind has its own list."""

    no_track: list[str] = field(default_factory=list)
    track_failed: list[str] = field(default_factory=list)
    uncertain: list[tuple[str, str, float]] = field(default_factory=list)
    no_speech: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    not_listed: list[str] = field(default_factory=list)
    mismatched: list[str] = field(default_factory=list)
    too_big: list[str] = field(default_factory=list)
    too_long: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        return [
            *(f"{name} has no sound track." for name in self.no_track),
            *(f"{name}'s sound track couldn't be read." for name in self.track_failed),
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


def header(width: int) -> str:
    return (
        f"{'file':<{width}}{'kind':<6}{'length':>6}  {'frames':>6}  {'language':<8}"
        f"  {'chunks':>6}  {'words':>5}  seen"
    )


def row_line(row: Row, width: int) -> str:
    language = "" if row.language is None else f"{row.language} {row.probability:.3f}"
    return (
        f"{row.name:<{width}}{row.kind:<6}{length(row.seconds):>6}  {row.frames:>6}"
        f"  {language:<8}  {row.chunks:>6}  {row.words:>5,}  {row.seen}"
    )


def all_line(rows: list[Row], width: int) -> str:
    frames = sum(row.frames for row in rows)
    chunks = sum(row.chunks for row in rows)
    words = sum(row.words for row in rows)
    new = sum(row.seen == "new" for row in rows)
    return (
        f"{'all':<{width}}{'':<6}{'':>6}  {frames:>6}  {'':<8}  {chunks:>6}  {words:>5,}"
        f"  {new:,} new, {len(rows) - new:,} seen again"
    )


def end_words(skipped: int, named: Named) -> str:
    """The counts a complete batch names. Each kind is left out when it's zero."""
    words = ["The batch is complete."]
    if skipped:
        counted = plural(skipped, "file was", "files were")
        words.append(f"{counted} skipped (not {KIND_NAMES}).")
    counts = (
        (len(named.no_track), "film", "films", "had no sound track."),
        (len(named.track_failed), "sound track", "sound tracks", "couldn't be read."),
        (len(named.uncertain), "language was", "languages were", "uncertain."),
        (len(named.no_speech), "film", "films", "had no speech."),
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
    """The words when listed films aren't in the folder. The run doesn't start."""
    if len(missing) == 1:
        first = f"1 listed film isn't in {shown}: {missing[0]}."
    else:
        first = f"{len(missing):,} listed films aren't in {shown}: {names_in_words(missing)}."
    return f"{first}\nRun uv run python scripts/get_media.py --kind video first."


class VideoReader:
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
        """entries is the manifest. new_engine gives a fresh engine for each soundtrack.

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
        """Reads every listed film. None means the run didn't start."""
        problem = self.ready()
        if problem is not None:
            self.err(problem)
            return None
        missing = sorted(name for name in self.listed if not (self.folder / name).is_file())
        if missing:
            self.err(missing_line(missing, self.shown))
            return None
        files = sorted(path for path in self.folder.iterdir() if path.is_file())
        films = [path for path in files if path.suffix.lower() in video.KINDS]
        skipped = len(files) - len(films)

        run_id = self.store.start_run(self.now(), SOURCE)
        listed_here = sum(path.name in self.listed for path in films)
        self.out(f"Reading run {run_id}: {plural(listed_here, 'film', 'films')} in {self.shown}.")
        self.out("")
        width = max([19, *(len(path.name) + 2 for path in films)])
        self.out(header(width))

        rows: list[Row] = []
        named = Named()
        current = ""
        try:
            for path in films:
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
            self.out("The next run video reads the films it didn't finish.")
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
        """Reads one film. It returns the film's table row. None means the film is only named."""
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
        kind = video.KINDS[path.suffix.lower()]
        known = self.store.find_media_record(SOURCE, sha)
        if known is not None:
            self.store.add_sighting(known["_id"], run_id, self.now())
            return self._seen_again(path.name, kind, known, named)
        try:
            seconds = audio.duration(path)
            if seconds > audio.MAX_SECONDS:
                named.too_long.append(path.name)
                return None
            frames = video.frames(path)
            sound = video.has_sound(path)
        except Exception:  # A film PyAV can't open is kept and named. The batch goes on.
            named.unreadable.append(path.name)
            record = self._record(run_id, entry, kind, body, sha, None)
            record["unreadable"] = True
            self.store.save_media_record(record)
            return None
        transcript = None
        missing_why = None
        if not sound:
            named.no_track.append(path.name)
            missing_why = NO_TRACK
        else:
            try:
                transcript = audio.transcribe(self.new_engine(), audio.decode(path))
            except Exception:  # The frames are kept. The film is named. The batch goes on.
                named.track_failed.append(path.name)
                missing_why = TRACK_FAILED
        self._save(run_id, entry, kind, body, sha, seconds, frames, transcript, missing_why)
        if transcript is None:
            return Row(path.name, kind, seconds, len(frames), None, None, 0, 0, "new")
        language = transcript.language
        if language.uncertain:
            named.uncertain.append((path.name, language.code, language.probability))
        if not transcript.chunks:
            named.no_speech.append(path.name)
        return Row(
            path.name,
            kind,
            seconds,
            len(frames),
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
        frames = self.store.frame_count(known["_id"])
        chunks = self.store.chunks_of(known["_id"])
        if chunks:
            code, probability = chunks[0]["language"], chunks[0]["language_probability"]
        else:
            code, probability = known.get("language"), known.get("language_probability")
        words = sum(len(chunk["words"]) for chunk in chunks)
        return Row(
            name, kind, known["duration"], frames, code, probability, len(chunks), words, "again"
        )

    def _record(
        self, run_id: str, entry: Entry, kind: str, body: bytes, sha: str, seconds: float | None
    ) -> dict[str, Any]:
        """The fields every film's record has. Broken films have them too."""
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
        frames: list[video.Frame],
        transcript: audio.Transcript | None,
        missing_why: str | None = None,
    ) -> None:
        record = self._record(run_id, entry, kind, body, sha, round(seconds, 3))
        self.store.save_frames(
            [
                {
                    "source": SOURCE,
                    "run": run_id,
                    "file": record["_id"],
                    "title": entry.title,
                    "number": frame.number,
                    "at": round(frame.at, 3),
                    "width": frame.width,
                    "height": frame.height,
                    "format": "webp",
                    "quality": video.FRAME_QUALITY,
                    "bytes": frame.webp,
                    "size": len(frame.webp),
                    "sha256": hashlib.sha256(frame.webp).hexdigest(),
                    "turned": frame.turned,
                }
                for frame in frames
            ]
        )
        if transcript is not None:
            language = transcript.language
            language_fields = {
                "language": language.code,
                "language_probability": round(language.probability, 3),
                "language_read_at": language.read_at,
                "language_uncertain": language.uncertain,
            }
            self.store.save_chunks(
                [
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
            )
            if not transcript.chunks:
                record.update(language_fields)
                record["sound_tags"] = [tag.as_dict() for tag in transcript.tags]
                record["read_at"] = record.pop("read_at")
        if missing_why is not None:
            record["transcript"] = missing_why
            record["read_at"] = record.pop("read_at")
        self.store.save_media_record(record)

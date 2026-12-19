"""Speech. PyAV decodes a file. whisper.cpp turns it into timed words and chunks.

The engine sits behind a small protocol. Tests pass a stand-in and never load the model.
"""

import contextlib
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import av
import numpy as np

SOURCE = "audio"
KINDS = {".mp3": "mp3", ".wav": "wav", ".flac": "flac", ".m4a": "m4a", ".ogg": "ogg"}
KIND_NAMES = "MP3, WAV, FLAC, M4A or OGG"

SAMPLE_RATE = 16_000
MAX_BYTES = 200 * 1024 * 1024
MAX_SECONDS = 30 * 60
# Under this probability the language is read again later in the file.
LANGUAGE_FLOOR = 0.8
LANGUAGE_READS = (0, 90, 180)
CHUNK_SECONDS = 60

BEAM = 5
THREADS = 4
# whisper.cpp's own defaults. They were measured and kept. They're passed in to make what ran plain.
DECODING = {
    "temperature": 0.0,
    "temperature_inc": 0.2,
    "entropy_thold": 2.4,
    "logprob_thold": -1.0,
    "no_speech_thold": 0.6,
    "no_context": True,
    "suppress_blank": True,
    "suppress_nst": False,
    "max_initial_ts": 1.0,
    "length_penalty": -1.0,
    "thold_pt": 0.01,
    "thold_ptsum": 0.01,
}
SETTINGS = {"beam": BEAM, "threads": THREADS, "word_split": True}

OPENS = ("[", "(")
CLOSES = ("]", ")")
DIALOGUE_DASH = "-"
# A tag that hasn't closed within this many words gives up.
TAG_WORDS = 6


@dataclass
class Word:
    text: str
    start: float
    end: float

    def as_dict(self) -> dict[str, Any]:
        return {"w": self.text, "start": round(self.start, 3), "end": round(self.end, 3)}


@dataclass
class Tag:
    text: str
    start: float
    end: float

    def as_dict(self) -> dict[str, Any]:
        return {"text": self.text, "start": round(self.start, 3), "end": round(self.end, 3)}


@dataclass
class Chunk:
    number: int
    words: list[Word]
    tags: list[Tag] = field(default_factory=list)

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


@dataclass
class Language:
    code: str
    probability: float
    read_at: int

    @property
    def uncertain(self) -> bool:
        """The stored number decides. It's rounded to three places. 0.7996 is kept as 0.800."""
        return round(self.probability, 3) < LANGUAGE_FLOOR


class Engine(Protocol):
    def detect(self, samples: np.ndarray, offset: int) -> tuple[str, float]:
        """The language heard from offset seconds on. Its probability comes second."""

    def words(self, samples: np.ndarray, language: str) -> list[tuple[float, float, str]]:
        """Each word whisper.cpp hears. Its start and end are in seconds."""


def duration(path: Path) -> float:
    """The length in seconds. It's read from the file's header. Nothing is decoded."""
    with av.open(str(path)) as container:
        if container.duration is not None:
            return container.duration / av.time_base
        stream = container.streams.audio[0]
        return float(stream.duration * stream.time_base)


def decode(path: Path) -> np.ndarray:
    """The sound as 16 kHz mono samples between -1 and 1."""
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    parts: list[np.ndarray] = []
    with av.open(str(path)) as container:
        for frame in container.decode(container.streams.audio[0]):
            parts += [out.to_ndarray().reshape(-1) for out in resampler.resample(frame)]
        parts += [out.to_ndarray().reshape(-1) for out in resampler.resample(None)]
    if not parts:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(parts).astype(np.float32) / 32768.0


def read_language(engine: Engine, samples: np.ndarray) -> Language:
    """Reads at 0 seconds. Under the floor it reads at 90 and 180 too and keeps the best.

    A later read happens only when the sound is longer than its offset.
    """
    seconds = len(samples) / SAMPLE_RATE
    code, probability = engine.detect(samples, 0)
    best = Language(code, probability, 0)
    if not best.uncertain:
        return best
    for offset in LANGUAGE_READS[1:]:
        if seconds <= offset:
            break
        code, probability = engine.detect(samples, offset)
        if probability > best.probability:
            best = Language(code, probability, offset)
    return best


def split_tags(raw: list[tuple[float, float, str]]) -> tuple[list[Word], list[Tag]]:
    """Spoken words and sound tags. A bare dash is dropped.

    A word that opens with [ or ( starts a tag. The tag runs to the first word holding ] or ).
    With none in its first 6 words, only the opening word is a tag and the rest stay speech.
    """
    items = [(start, end, text.strip()) for start, end, text in raw if text.strip()]
    words: list[Word] = []
    tags: list[Tag] = []
    at = 0
    while at < len(items):
        start, end, text = items[at]
        if text.startswith(OPENS):
            window = items[at : at + TAG_WORDS]
            closing = next(
                (place for place, item in enumerate(window) if any(c in item[2] for c in CLOSES)),
                None,
            )
            taken = window[: closing + 1] if closing is not None else window[:1]
            tags.append(Tag(" ".join(item[2] for item in taken), taken[0][0], taken[-1][1]))
            at += len(taken)
            continue
        if text != DIALOGUE_DASH:
            words.append(Word(text, start, end))
        at += 1
    return words, tags


def share_spans(words: list[Word]) -> list[Word]:
    """Zero-length words share the span of the next word that has a length and the same start.

    The span is split evenly between them. A run with no such word after it keeps zero length.
    """
    shared = [Word(word.text, word.start, word.end) for word in words]
    at = 0
    while at < len(shared):
        if shared[at].end > shared[at].start:
            at += 1
            continue
        last = at
        while last < len(shared) and shared[last].end <= shared[last].start:
            last += 1
        if last < len(shared) and shared[last].start == shared[at].start:
            start, end = shared[last].start, shared[last].end
            step = (end - start) / (last - at + 1)
            for place, word in enumerate(shared[at : last + 1]):
                word.start = start + step * place
                word.end = start + step * (place + 1)
        at = last + 1
    return shared


def chunk_words(words: list[Word], tags: list[Tag]) -> list[Chunk]:
    """Chunks of about 60 seconds. A chunk ends at the first word that reaches 60 seconds.

    Each tag goes in the chunk whose time holds its start. Tags before the first word go in the
    first chunk. Tags alone make no chunk.
    """
    chunks: list[Chunk] = []
    current: list[Word] = []
    for word in words:
        current.append(word)
        if word.end - current[0].start >= CHUNK_SECONDS:
            chunks.append(Chunk(len(chunks) + 1, current))
            current = []
    if current:
        chunks.append(Chunk(len(chunks) + 1, current))
    for tag in tags:
        if not chunks:
            break
        home = chunks[0]
        for chunk in chunks:
            if chunk.start <= tag.start:
                home = chunk
        home.tags.append(tag)
    return chunks


@dataclass
class Transcript:
    language: Language
    chunks: list[Chunk]
    tags: list[Tag]

    @property
    def word_count(self) -> int:
        return sum(len(chunk.words) for chunk in self.chunks)


def transcribe(engine: Engine, samples: np.ndarray) -> Transcript:
    language = read_language(engine, samples)
    words, tags = split_tags(engine.words(samples, language.code))
    words = share_spans(words)
    return Transcript(language, chunk_words(words, tags), tags)


@contextlib.contextmanager
def quiet() -> Iterator[None]:
    """Points the process's own output streams at nothing. whisper.cpp writes to them directly."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved = [os.dup(1), os.dup(2)]
    with open(os.devnull, "w") as nothing:
        os.dup2(nothing.fileno(), 1)
        os.dup2(nothing.fileno(), 2)
        try:
            yield
        finally:
            os.dup2(saved[0], 1)
            os.dup2(saved[1], 2)
            for handle in saved:
                os.close(handle)


class Whisper:
    """whisper.cpp's small model through pywhispercpp. It loads on the first use."""

    def __init__(self, model_path: Path) -> None:
        self.model_path = model_path
        self._model: Any = None

    def _loaded(self) -> Any:
        if self._model is None:
            from pywhispercpp.model import Model

            with quiet():
                self._model = Model(
                    str(self.model_path),
                    params_sampling_strategy=1,
                    redirect_whispercpp_logs_to=None,
                    beam_search={"beam_size": BEAM, "patience": -1.0},
                    n_threads=THREADS,
                    print_progress=False,
                    vad=False,
                    **DECODING,
                )
        return self._model

    def detect(self, samples: np.ndarray, offset: int) -> tuple[str, float]:
        model = self._loaded()
        with quiet():
            (code, probability), _ = model.auto_detect_language(
                samples, offset_ms=offset * 1000, n_threads=THREADS
            )
        return code, float(probability)

    def words(self, samples: np.ndarray, language: str) -> list[tuple[float, float, str]]:
        model = self._loaded()
        with quiet():
            segments = model.transcribe(
                samples, language=language, token_timestamps=True, max_len=1, split_on_word=True
            )
        return [(segment.t0 / 100, segment.t1 / 100, segment.text) for segment in segments]

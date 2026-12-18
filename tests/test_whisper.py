"""whisper.cpp on the four fetched MP3s and the four films. They need the model and the media.

Each takes minutes.

Nobody has listened to the films. No test holds their words. Each test checks the language,
a word count from the file's length, times in order and that no six-word run repeats
more than 5 times.
"""

from collections import Counter
from itertools import pairwise
from pathlib import Path

import pytest

from datapipeline.sources import audio

ROOT = Path(__file__).resolve().parents[1]
MP3S = ["HowtoKee1949.mp3", "OfficeCo1952.mp3", "OfficeEt1950.mp3", "selling_as_a_career.mp3"]
FILMS = [
    "HowtoKee1949_512kb.mp4",
    "OfficeCo1952_512kb.mp4",
    "OfficeEt1950_512kb.mp4",
    "selling_as_a_career_512kb.mp4",
]
SOUNDS = [("audio", name) for name in MP3S] + [("video", name) for name in FILMS]
# Speech runs between 100 and 180 words a minute over the file's whole length.
SLOWEST, FASTEST = 100, 180
RUN_WORDS = 6
MOST_REPEATS = 5


@pytest.fixture
def engine():
    """A fresh model for each file. A loaded one carries something over between files."""
    return audio.Whisper(ROOT / "models" / "ggml-small.bin")


@pytest.mark.whisper
@pytest.mark.parametrize(("folder", "name"), SOUNDS)
def test_a_film_transcribes_to_plausible_english(engine, folder, name):
    path = ROOT / "media" / folder / name
    minutes = audio.duration(path) / 60
    transcript = audio.transcribe(engine, audio.decode(path))
    assert transcript.language.code == "en"
    assert not transcript.language.uncertain
    assert SLOWEST * minutes <= transcript.word_count <= FASTEST * minutes
    words = [word for chunk in transcript.chunks for word in chunk.words]
    assert all(word.start <= word.end for word in words)
    assert all(first.start <= second.start for first, second in pairwise(words))
    texts = [word.text.lower() for word in words]
    runs = Counter(tuple(texts[at : at + RUN_WORDS]) for at in range(len(texts) - RUN_WORDS + 1))
    assert max(runs.values()) <= MOST_REPEATS

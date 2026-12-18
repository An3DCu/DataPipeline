"""Words, tags, chunks and language reads on hand-built lists. A stand-in engine answers.

The tone is written with Python's wave module. Its length is known before PyAV reads it.
"""

import math
import os
import struct
import wave

import numpy as np
import pytest

from datapipeline.media import Entry
from datapipeline.read_audio import (
    Named,
    Row,
    all_line,
    end_words,
    header,
    length,
    missing_line,
    model_fields,
    model_problem,
    row_line,
)
from datapipeline.sources import audio
from datapipeline.sources.audio import Word


def words_of(items):
    return [(word.text, round(word.start, 3), round(word.end, 3)) for word in items]


def test_tags_join_across_words_and_a_bare_dash_is_dropped():
    raw = [
        (0.02, 1.5, " (dramatic"),
        (1.5, 3.4, " music)"),
        (69.76, 69.76, " This"),
        (69.76, 69.9, " -"),
        (70.0, 70.4, " looks"),
        (71.0, 72.0, " [Music]"),
        (73.0, 73.5, " "),
    ]
    words, tags = audio.split_tags(raw)
    assert words_of(words) == [("This", 69.76, 69.76), ("looks", 70.0, 70.4)]
    assert [(tag.text, tag.start, tag.end) for tag in tags] == [
        ("(dramatic music)", 0.02, 3.4),
        ("[Music]", 71.0, 72.0),
    ]


def test_zero_length_words_share_the_next_span():
    # Three words start at 1.0. The third runs to 1.6. Each gets 0.2 seconds.
    words = [Word("a", 1.0, 1.0), Word("b", 1.0, 1.0), Word("c", 1.0, 1.6), Word("d", 2.0, 2.4)]
    assert words_of(audio.share_spans(words)) == [
        ("a", 1.0, 1.2),
        ("b", 1.2, 1.4),
        ("c", 1.4, 1.6),
        ("d", 2.0, 2.4),
    ]


def test_a_run_at_the_end_or_before_another_start_keeps_zero_length():
    words = [Word("x", 2.0, 2.0), Word("y", 2.5, 3.0), Word("z", 4.0, 4.0)]
    assert words_of(audio.share_spans(words)) == [("x", 2.0, 2.0), ("y", 2.5, 3.0), ("z", 4.0, 4.0)]


def test_chunks_end_at_the_first_word_that_reaches_60_seconds():
    # One word every 10 seconds from 0 to 130. Each is 1 second long.
    words = [Word(f"w{at}", at, at + 1) for at in range(0, 140, 10)]
    tags = [audio.Tag("[a]", -5, -4), audio.Tag("[b]", 65, 66), audio.Tag("[c]", 75, 76)]
    chunks = audio.chunk_words(words, tags)
    # The word at 60 ends at 61. The first chunk holds 0 to 60. The second starts at 70.
    assert [len(chunk.words) for chunk in chunks] == [7, 7]
    assert (chunks[0].start, chunks[0].end) == (0, 61)
    assert (chunks[1].start, chunks[1].end) == (70, 131)
    assert [tag.text for tag in chunks[0].tags] == ["[a]", "[b]"]
    assert [tag.text for tag in chunks[1].tags] == ["[c]"]
    assert chunks[0].text.startswith("w0 w10 w20")


def test_tags_alone_make_no_chunk():
    assert audio.chunk_words([], [audio.Tag("[Music]", 0, 30)]) == []


class Engine:
    """Answers each offset with a language and probability. It keeps the offsets it was asked."""

    def __init__(self, reads, words=()):
        self.reads = reads
        self.asked = []
        self.heard = list(words)

    def detect(self, samples, offset):
        self.asked.append(offset)
        return self.reads[offset]

    def words(self, samples, language):
        return self.heard


def seconds_of_silence(seconds):
    return np.zeros(int(seconds * audio.SAMPLE_RATE), dtype=np.float32)


def test_a_sure_language_is_read_once():
    engine = Engine({0: ("en", 0.95)})
    language = audio.read_language(engine, seconds_of_silence(600))
    assert (language.code, language.probability, language.read_at) == ("en", 0.95, 0)
    assert engine.asked == [0]
    assert not language.uncertain


def test_an_unsure_language_is_read_at_90_and_180_and_the_best_kept():
    engine = Engine({0: ("en", 0.6), 90: ("en", 0.99), 180: ("en", 0.97)})
    language = audio.read_language(engine, seconds_of_silence(600))
    assert (language.probability, language.read_at) == (0.99, 90)
    assert engine.asked == [0, 90, 180]


def test_a_short_file_is_read_only_inside_itself():
    engine = Engine({0: ("en", 0.6), 90: ("en", 0.99)})
    language = audio.read_language(engine, seconds_of_silence(100))
    assert engine.asked == [0, 90]
    assert language.read_at == 90
    engine = Engine({0: ("en", 0.6)})
    language = audio.read_language(engine, seconds_of_silence(60))
    assert engine.asked == [0]
    assert language.uncertain


def tone(path, seconds, rate=8000):
    """A 440 Hz tone, written as 16-bit mono samples."""
    frames = b"".join(
        struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * n / rate)))
        for n in range(int(seconds * rate))
    )
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(frames)


def test_a_generated_tone_decodes_to_its_length(tmp_path):
    path = tmp_path / "tone.wav"
    tone(path, 2.5)
    assert audio.duration(path) == pytest.approx(2.5)
    samples = audio.decode(path)
    # 2.5 seconds at 16,000 samples a second is 40,000 samples.
    assert abs(len(samples) - 40_000) <= 16
    assert -1.0 <= samples.min() < 0 < samples.max() <= 1.0


def test_quiet_hides_what_is_written_straight_to_the_streams(capfd):
    with audio.quiet():
        os.write(2, b"whisper_model_load: loading model\n")
        os.write(1, b"progress\n")
    os.write(2, b"after\n")
    captured = capfd.readouterr()
    assert captured.err == "after\n"
    assert captured.out == ""


MODEL = Entry(
    name="ggml-small.bin",
    kind="model",
    title="Whisper small, ggml format",
    url="https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c/ggml-small.bin",
    page="https://huggingface.co/ggerganov/whisper.cpp",
    license="MIT",
    author="ggerganov",
    size=5,
    sha1="0" * 40,
    sha256="2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824",
)


def test_the_commit_comes_from_the_model_url():
    assert model_fields(MODEL) == {
        "file": "ggml-small.bin",
        "commit": "5359861c",
        "sha256": MODEL.sha256,
    }


def test_a_missing_or_changed_model_stops_the_run(tmp_path):
    path = tmp_path / "ggml-small.bin"
    fetch = "Run uv run python scripts/get_media.py --kind model first."
    assert model_problem(path, MODEL, "models/ggml-small.bin") == (
        f"The whisper.cpp model isn't in models/: ggml-small.bin.\n{fetch}"
    )
    path.write_bytes(b"world")
    assert model_problem(path, MODEL, "models/ggml-small.bin") == (
        f"models/ggml-small.bin doesn't match the manifest.\n{fetch}"
    )
    # The sha256 in MODEL is the hash of "hello".
    path.write_bytes(b"hello")
    assert model_problem(path, MODEL, "models/ggml-small.bin") is None


def test_the_table_matches_the_approved_preview():
    rows = [
        Row("HowtoKee1949.mp3", "mp3", 682.27, "en", 0.999, 11, 1432, "new"),
        Row("OfficeCo1952.mp3", "mp3", 686.50, "en", 0.990, 11, 1328, "new"),
        Row("OfficeEt1950.mp3", "mp3", 794.72, "en", 0.998, 13, 1422, "new"),
        Row("selling_as_a_career.mp3", "mp3", 633.12, "en", 0.984, 11, 1139, "new"),
    ]
    width = 25
    assert header(width) == "file                     kind  length  language  chunks  words  seen"
    assert [row_line(row, width) for row in rows] == [
        "HowtoKee1949.mp3         mp3    11:22  en 0.999      11  1,432  new",
        "OfficeCo1952.mp3         mp3    11:26  en 0.990      11  1,328  new",
        "OfficeEt1950.mp3         mp3    13:14  en 0.998      13  1,422  new",
        "selling_as_a_career.mp3  mp3    10:33  en 0.984      11  1,139  new",
    ]
    assert all_line(rows, width) == (
        "all                                                  46  5,321  4 new, 0 seen again"
    )


def test_length_is_minutes_and_seconds():
    assert [length(s) for s in (0, 59.9, 60, 682.27)] == ["0:00", "0:59", "1:00", "11:22"]


def test_the_named_lines_and_the_end_line():
    named = Named(
        uncertain=[("quiet.mp3", "en", 0.612)],
        no_speech=["silent.wav"],
        unreadable=["broken.mp3"],
        not_listed=["extra.mp3"],
        mismatched=["changed.mp3"],
        too_big=["big.wav"],
        too_long=["long.mp3"],
    )
    assert named.lines() == [
        "quiet.mp3's language is uncertain (en 0.612).",
        "silent.wav had no speech.",
        "broken.mp3 couldn't be read.",
        "extra.mp3 isn't in the manifest. It wasn't read.",
        "changed.mp3 doesn't match the manifest. It wasn't read.",
        "big.wav is over 200 MB. It wasn't read.",
        "long.mp3 is over 30 minutes. It wasn't read.",
    ]
    assert end_words(1, named) == (
        "The batch is complete. 1 file was skipped (not MP3, WAV, FLAC, M4A or OGG). "
        "1 language was uncertain. 1 file had no speech. 1 file couldn't be read. "
        "1 file wasn't in the manifest. 1 file didn't match the manifest. "
        "1 file was too big. 1 file was too long."
    )


def test_missing_audio_files_are_named_with_the_fetch_command():
    assert missing_line(["a.mp3", "b.mp3"], "media/audio") == (
        "2 listed audio files aren't in media/audio: a.mp3 and b.mp3.\n"
        "Run uv run python scripts/get_media.py --kind audio first."
    )
    assert missing_line(["a.mp3"], "media/audio").startswith(
        "1 listed audio file isn't in media/audio: a.mp3."
    )


def test_the_rounded_probability_decides_the_flag():
    # 0.7996 is stored and printed as 0.800, so it isn't uncertain. 0.7994 is 0.799.
    assert not audio.Language("en", 0.7996, 0).uncertain
    assert audio.Language("en", 0.7994, 0).uncertain


def test_a_bracket_with_punctuation_after_it_still_closes_a_tag():
    words, tags = audio.split_tags([(0.0, 1.0, " [Music]."), (1.0, 1.5, " Hello")])
    assert [tag.text for tag in tags] == ["[Music]."]
    assert [word.text for word in words] == ["Hello"]


def test_an_unclosed_tag_gives_up_after_6_words():
    texts = ["(", "a", "b", "c", "d", "e", "f", "g"]
    raw = [(float(at), at + 0.5, text) for at, text in enumerate(texts)]
    words, tags = audio.split_tags(raw)
    # "(" opens a tag. No closing bracket comes in its first 6 words. It stands alone.
    assert [tag.text for tag in tags] == ["("]
    assert [word.text for word in words] == ["a", "b", "c", "d", "e", "f", "g"]

"""The records run audio keeps in MongoDB. A stand-in engine answers. Compose must be running.

The sound files are tones written in each test. The stand-in says which words it heard.
"""

import hashlib
from datetime import UTC, datetime

import pytest

from datapipeline.media import Entry
from datapipeline.read_audio import AudioReader
from datapipeline.runs import COMPLETE, PARTIAL
from test_audio import MODEL, tone

AT = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
HEARD = [
    (0.0, 2.0, " [Music]"),
    (3.0, 3.0, " Hello"),
    (3.0, 3.4, " there."),
    (70.0, 70.5, " Later."),
]


class Engines:
    """Makes a stand-in engine per file. It counts the files transcribed across all of them."""

    def __init__(self, heard=HEARD, stop_at=None):
        self.heard = heard
        self.calls = 0
        self.made = 0
        self.stop_at = stop_at

    def __call__(self):
        self.made += 1
        return self

    def detect(self, samples, offset):
        return ("en", 0.97)

    def words(self, samples, language):
        self.calls += 1
        if self.stop_at == self.calls:
            raise KeyboardInterrupt
        return self.heard


def listed(path):
    body = path.read_bytes()
    return Entry(
        name=path.name,
        kind="audio",
        title=path.stem,
        url=f"https://example.org/{path.name}",
        page=f"https://example.org/page/{path.name}",
        license="PD",
        author="Someone Made Up",
        size=len(body),
        sha1=hashlib.sha1(body, usedforsecurity=False).hexdigest(),
        sha256=hashlib.sha256(body).hexdigest(),
    )


def reader(store, folder, entries, engine):
    lines, errors = [], []
    run = AudioReader(
        store,
        folder,
        "media/audio",
        [*entries, MODEL],
        engine,
        out=lines.append,
        err=errors.append,
        now=lambda: AT,
    )
    return run, lines, errors


@pytest.mark.stores
def test_chunks_and_a_record_then_a_sighting(store, tmp_path):
    tone(tmp_path / "a.wav", 1.0)
    (tmp_path / "notes.txt").write_text("not sound")
    entries = [listed(tmp_path / "a.wav")]
    engine = Engines()
    run, lines, errors = reader(store, tmp_path, entries, engine)
    assert run.run() == COMPLETE
    assert errors == []
    assert lines[0] == "Reading run r0001: 1 audio file in media/audio."
    assert (
        lines[-1] == "The batch is complete. 1 file was skipped (not MP3, WAV, FLAC, M4A or OGG)."
    )
    record = store.files.find_one({"name": "a.wav"})
    assert record["source"] == "audio"
    assert record["duration"] == pytest.approx(1.0)
    chunks = store.chunks_of(record["_id"])
    # "Hello" and "there." share 3.0 to 3.4. "Later." is the first word past 60 seconds.
    assert [chunk["text"] for chunk in chunks] == ["Hello there. Later."]
    assert chunks[0]["words"][0] == {"w": "Hello", "start": 3.0, "end": 3.2}
    assert chunks[0]["sound_tags"] == [{"text": "[Music]", "start": 0.0, "end": 2.0}]
    assert chunks[0]["model"]["commit"] == "5359861c"
    assert chunks[0]["language_read_at"] == 0

    run, lines, _ = reader(store, tmp_path, entries, engine)
    assert run.run() == COMPLETE
    assert (engine.calls, engine.made) == (1, 1)
    # The row is built from the column widths. The file column is 19 wide.
    # Kind and length take 6, language 8, chunks 6 and words 5.
    expected = (
        "a.wav".ljust(19)
        + "wav".ljust(6)
        + "0:01".rjust(6)
        + "  "
        + "en 0.970".ljust(8)
        + "  "
        + "1".rjust(6)
        + "  "
        + "3".rjust(5)
        + "  again"
    )
    assert lines[3] == expected
    assert [seen["run"] for seen in store.files.find_one({"name": "a.wav"})["sightings"]] == [
        "r0001",
        "r0002",
    ]


@pytest.mark.stores
def test_no_speech_keeps_the_language_in_the_record(store, tmp_path):
    tone(tmp_path / "music.wav", 1.0)
    run, lines, _ = reader(
        store, tmp_path, [listed(tmp_path / "music.wav")], Engines([(0.0, 1.0, " [Music]")])
    )
    assert run.run() == COMPLETE
    assert "music.wav had no speech." in lines
    record = store.files.find_one({"name": "music.wav"})
    assert record["language"] == "en"
    assert record["sound_tags"] == [{"text": "[Music]", "start": 0.0, "end": 1.0}]
    assert store.transcripts.count_documents({}) == 0


@pytest.mark.stores
def test_unlisted_changed_and_broken_files_are_named(store, tmp_path):
    tone(tmp_path / "good.wav", 0.5)
    tone(tmp_path / "changed.wav", 0.5)
    tone(tmp_path / "extra.wav", 0.5)
    (tmp_path / "broken.mp3").write_bytes(b"not sound at all")
    changed = listed(tmp_path / "changed.wav")
    tone(tmp_path / "changed.wav", 0.6)
    entries = [listed(tmp_path / "good.wav"), changed, listed(tmp_path / "broken.mp3")]
    run, lines, _ = reader(store, tmp_path, entries, Engines())
    assert run.run() == COMPLETE
    assert "broken.mp3 couldn't be read." in lines
    assert "changed.wav doesn't match the manifest. It wasn't read." in lines
    assert "extra.wav isn't in the manifest. It wasn't read." in lines
    assert store.files.find_one({"name": "broken.mp3"})["unreadable"] is True


@pytest.mark.stores
def test_ctrl_c_saves_a_partial_run_and_half_a_file_leaves_nothing(store, tmp_path):
    tone(tmp_path / "a.wav", 0.5)
    tone(tmp_path / "b.wav", 0.6)
    entries = [listed(tmp_path / "a.wav"), listed(tmp_path / "b.wav")]
    run, lines, _ = reader(store, tmp_path, entries, Engines(stop_at=2))
    assert run.run() == PARTIAL
    assert lines[-3:] == [
        "The batch is partial. It stopped at b.wav.",
        "It was stopped by hand.",
        "The next run audio reads the files it didn't finish.",
    ]
    assert store.runs.find_one({"_id": "r0001"})["state"] == PARTIAL
    assert store.files.find_one({"name": "a.wav"}) is not None
    assert store.files.find_one({"name": "b.wav"}) is None
    assert store.transcripts.count_documents({}) == 1


@pytest.mark.stores
def test_a_missing_file_or_model_stops_the_run_before_it_starts(store, tmp_path):
    run, lines, errors = reader(store, tmp_path, [listed_missing()], Engines())
    assert run.run() is None
    assert errors == [
        "1 listed audio file isn't in media/audio: gone.mp3.\n"
        "Run uv run python scripts/get_media.py --kind audio first."
    ]
    run = AudioReader(
        store, tmp_path, "media/audio", [MODEL], Engines(), err=errors.append, ready=lambda: "no"
    )
    assert run.run() is None
    assert errors[-1] == "no"
    assert store.runs.count_documents({}) == 0


def listed_missing():
    return Entry("gone.mp3", "audio", "gone", "u", "p", "PD", "a", 1, "0" * 40, "0" * 64)


class Failing(Engines):
    def words(self, samples, language):
        raise RuntimeError("the engine broke")


@pytest.mark.stores
def test_an_engine_error_counts_the_file_as_unreadable(store, tmp_path):
    tone(tmp_path / "a.wav", 0.5)
    run, lines, _ = reader(store, tmp_path, [listed(tmp_path / "a.wav")], Failing())
    assert run.run() == COMPLETE
    assert "a.wav couldn't be read." in lines
    record = store.files.find_one({"name": "a.wav"})
    assert record["unreadable"] is True
    assert record["transcript"] == "engine failed"
    assert store.transcripts.count_documents({}) == 0

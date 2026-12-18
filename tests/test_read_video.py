"""The records run video keeps in MongoDB. A stand-in engine answers. Compose must be running.

The films are written in each test. The stand-in says which words it heard.
"""

import hashlib
from datetime import UTC, datetime

import pytest

from datapipeline.media import Entry
from datapipeline.read_video import VideoReader
from datapipeline.runs import COMPLETE, PARTIAL
from test_audio import MODEL
from test_read_audio import HEARD, Engines
from test_video import write_video

AT = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def listed(path):
    body = path.read_bytes()
    return Entry(
        name=path.name,
        kind="video",
        title=path.stem,
        url=f"https://example.org/{path.name}",
        page=f"https://example.org/page/{path.name}",
        license="PD",
        author="Someone Made Up",
        size=len(body),
        sha1=hashlib.sha1(body, usedforsecurity=False).hexdigest(),
        sha256=hashlib.sha256(body).hexdigest(),
    )


def reader(store, folder, entries, engines):
    lines, errors = [], []
    run = VideoReader(
        store,
        folder,
        "media/video",
        [*entries, MODEL],
        engines,
        out=lines.append,
        err=errors.append,
        now=lambda: AT,
    )
    return run, lines, errors


class Failing(Engines):
    def words(self, samples, language):
        raise RuntimeError("the engine broke")


@pytest.mark.stores
def test_frames_chunks_and_a_record_then_a_sighting(store, tmp_path):
    write_video(tmp_path / "a.mp4", seconds=40, sound=True)
    entries = [listed(tmp_path / "a.mp4")]
    engines = Engines()
    run, lines, errors = reader(store, tmp_path, entries, engines)
    assert run.run() == COMPLETE
    assert errors == []
    assert lines[0] == "Reading run r0001: 1 film in media/video."
    record = store.files.find_one({"name": "a.mp4"})
    assert record["source"] == "video"
    frames = list(store.frames.find({"file": record["_id"]}, sort=[("number", 1)]))
    # 40 seconds at one frame a second reach the marks at 0 and 30.
    assert [frame["at"] for frame in frames] == [0.0, 30.0]
    assert frames[0]["format"] == "webp"
    assert frames[0]["quality"] == 80
    assert frames[0]["turned"] is False
    assert "transcript" not in record
    chunks = store.chunks_of(record["_id"])
    assert [chunk["text"] for chunk in chunks] == ["Hello there. Later."]
    assert chunks[0]["source"] == "video"
    assert len(HEARD) == 4

    run, lines, _ = reader(store, tmp_path, entries, engines)
    assert run.run() == COMPLETE
    assert (engines.calls, engines.made) == (1, 1)
    # The row is built from the column widths. The file column is 19 wide.
    # Kind, length and frames take 6, language 8, chunks 6 and words 5.
    expected = (
        "a.mp4".ljust(19)
        + "mp4".ljust(6)
        + "0:40".rjust(6)
        + "  "
        + "2".rjust(6)
        + "  "
        + "en 0.970".ljust(8)
        + "  "
        + "1".rjust(6)
        + "  "
        + "3".rjust(5)
        + "  again"
    )
    assert lines[3] == expected
    assert store.frames.count_documents({}) == 2


@pytest.mark.stores
def test_a_film_with_no_sound_track_keeps_its_frames(store, tmp_path):
    write_video(tmp_path / "mute.mp4", seconds=31)
    run, lines, _ = reader(store, tmp_path, [listed(tmp_path / "mute.mp4")], Engines())
    assert run.run() == COMPLETE
    assert "mute.mp4 has no sound track." in lines
    assert store.frames.count_documents({}) == 2
    assert store.transcripts.count_documents({}) == 0
    record = store.files.find_one({"name": "mute.mp4"})
    assert "language" not in record
    assert record["transcript"] == "no sound track"


@pytest.mark.stores
def test_a_failed_sound_track_keeps_the_frames(store, tmp_path):
    write_video(tmp_path / "hiss.mp4", seconds=2, sound=True)
    run, lines, _ = reader(store, tmp_path, [listed(tmp_path / "hiss.mp4")], Failing())
    assert run.run() == COMPLETE
    assert "hiss.mp4's sound track couldn't be read." in lines
    assert store.frames.count_documents({}) == 1
    record = store.files.find_one({"name": "hiss.mp4"})
    assert record.get("unreadable") is None
    assert record["transcript"] == "sound track failed"


@pytest.mark.stores
def test_ctrl_c_saves_a_partial_run_and_half_a_film_leaves_nothing(store, tmp_path):
    write_video(tmp_path / "a.mp4", seconds=2, sound=True)
    write_video(tmp_path / "b.mp4", seconds=3, sound=True)
    entries = [listed(tmp_path / "a.mp4"), listed(tmp_path / "b.mp4")]
    run, lines, _ = reader(store, tmp_path, entries, Engines(stop_at=2))
    assert run.run() == PARTIAL
    assert lines[-3:] == [
        "The batch is partial. It stopped at b.mp4.",
        "It was stopped by hand.",
        "The next run video reads the films it didn't finish.",
    ]
    assert store.files.find_one({"name": "b.mp4"}) is None
    assert store.frames.count_documents({}) == 1


@pytest.mark.stores
def test_unlisted_changed_and_broken_films_are_named(store, tmp_path):
    write_video(tmp_path / "good.mp4", seconds=2)
    write_video(tmp_path / "changed.mp4", seconds=2)
    write_video(tmp_path / "extra.mp4", seconds=2)
    (tmp_path / "broken.mp4").write_bytes(b"not a film")
    changed = listed(tmp_path / "changed.mp4")
    write_video(tmp_path / "changed.mp4", seconds=3)
    entries = [listed(tmp_path / "good.mp4"), changed, listed(tmp_path / "broken.mp4")]
    run, lines, _ = reader(store, tmp_path, entries, Engines())
    assert run.run() == COMPLETE
    assert "broken.mp4 couldn't be read." in lines
    assert "changed.mp4 doesn't match the manifest. It wasn't read." in lines
    assert "extra.mp4 isn't in the manifest. It wasn't read." in lines
    assert store.files.find_one({"name": "broken.mp4"})["unreadable"] is True

"""The words run images prints and the records it keeps in MongoDB.

The store tests need Compose. They use photos built in each test and a manifest of their own.
"""

import hashlib
import io
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from conftest import no_ctrl_c_gets_out
from datapipeline.media import Entry
from datapipeline.read_images import (
    ImageReader,
    Named,
    Row,
    end_words,
    missing_line,
    table_lines,
)
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import images

AT = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def test_the_table_lines_up_its_columns():
    rows = [
        Row("2018-10-20_Busan.jpg", "jpeg", 1280, 960, False, "new"),
        Row("BOSS_SISU_forklift_at_Dover_pic2.JPG", "jpeg", 4320, 3240, True, "again"),
    ]
    assert table_lines(rows) == [
        "file                                  kind  width  height  turned  seen",
        "2018-10-20_Busan.jpg                  jpeg   1280     960  no      new",
        "BOSS_SISU_forklift_at_Dover_pic2.JPG  jpeg   4320    3240  yes     again",
        "all                                   1 new, 1 seen again",
    ]


def test_the_named_lines_and_the_end_line():
    named = Named(
        unreadable=["broken.jpg"],
        not_listed=["extra.jpg"],
        mismatched=["changed.jpg"],
        too_big=[("big.jpg", "is over 15 MB"), ("huge.jpg", "is over 89.5 million pixels")],
        animated=["moving.webp"],
        copy_not_kept=["huge.png"],
    )
    assert named.lines() == [
        "broken.jpg couldn't be read.",
        "extra.jpg isn't in the manifest. It wasn't read.",
        "changed.jpg doesn't match the manifest. It wasn't read.",
        "big.jpg is over 15 MB. It wasn't read.",
        "huge.jpg is over 89.5 million pixels. It wasn't read.",
        "moving.webp is animated. It wasn't read.",
        "huge.png's WebP copy is over 15 MB. It wasn't kept.",
    ]
    assert end_words(1, named) == (
        "The batch is complete. 1 file was skipped (not JPEG, PNG or WebP). "
        "1 file couldn't be read. 1 file wasn't in the manifest. "
        "1 file didn't match the manifest. 2 files were too big. "
        "1 file was animated. 1 WebP copy wasn't kept."
    )
    assert end_words(0, Named()) == "The batch is complete."


def test_missing_photos_are_named_with_the_fetch_command():
    assert missing_line(["a.jpg", "b.jpg"], "media/images") == (
        "2 listed photos aren't in media/images: a.jpg and b.jpg.\n"
        "Run uv run python scripts/get_media.py --kind image first."
    )
    assert missing_line(["a.jpg"], "media/images").startswith(
        "1 listed photo isn't in media/images: a.jpg."
    )


def photo_bytes(width: int, height: int, shade: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (shade, 40, 40)).save(out, "JPEG", quality=90)
    return out.getvalue()


def listed(name: str, body: bytes) -> Entry:
    return Entry(
        name=name,
        kind="image",
        title=name,
        url=f"https://example.org/{name}",
        page=f"https://example.org/page/{name}",
        license="CC0",
        author="Someone Made Up",
        size=len(body),
        sha1=hashlib.sha1(body, usedforsecurity=False).hexdigest(),
        sha256=hashlib.sha256(body).hexdigest(),
    )


def reader(store, folder: Path, entries: list[Entry]):
    lines, errors = [], []
    run = ImageReader(
        store, folder, "media/images", entries, out=lines.append, err=errors.append, now=lambda: AT
    )
    return run, lines, errors


@pytest.mark.stores
def test_a_first_run_keeps_each_photo_and_a_second_adds_a_sighting(store, tmp_path):
    first, second = photo_bytes(640, 480, 200), photo_bytes(100, 50, 90)
    (tmp_path / "a.jpg").write_bytes(first)
    (tmp_path / "b.jpg").write_bytes(second)
    (tmp_path / "notes.txt").write_text("not a photo")
    entries = [listed("a.jpg", first), listed("b.jpg", second)]

    run, lines, errors = reader(store, tmp_path, entries)
    assert run.run() == COMPLETE
    assert errors == []
    assert lines[0] == "Reading run r0001: 2 photos in media/images."
    assert lines[-1] == "The batch is complete. 1 file was skipped (not JPEG, PNG or WebP)."
    record = store.files.find_one({"name": "a.jpg"})
    assert record["source"] == "image"
    assert record["run"] == "r0001"
    assert record["sightings"] == [{"run": "r0001", "at": AT}]
    assert record["sha256"] == hashlib.sha256(first).hexdigest()
    assert record["manifest"]["license"] == "CC0"
    assert store.media_bytes(record["original"]) == first
    assert record["thumbnail"]["width"] == 320
    assert record["thumbnail"]["height"] == 240
    assert record["webp"]["quality"] == 90

    run, lines, _ = reader(store, tmp_path, entries)
    assert run.run() == COMPLETE
    # The first column is 19 wide for short names. "all" is followed by 16 spaces.
    assert lines[-3] == "all" + " " * 16 + "0 new, 2 seen again"
    record = store.files.find_one({"name": "a.jpg"})
    assert [seen["run"] for seen in record["sightings"]] == ["r0001", "r0002"]
    assert store.files.count_documents({}) == 2


@pytest.mark.stores
def test_bytes_are_stored_once_per_hash(store):
    body = b"the same bytes"
    first = store.put_media("r0001", "image", "original", "x.jpg", body)
    again = store.put_media("r0002", "image", "stripped", "y.jpg", body)
    assert first == again
    assert store.media_files.count_documents({}) == 1


@pytest.mark.stores
def test_unlisted_changed_and_broken_photos_are_named(store, tmp_path):
    good, changed = photo_bytes(40, 30, 10), photo_bytes(40, 30, 20)
    (tmp_path / "good.jpg").write_bytes(good)
    (tmp_path / "changed.jpg").write_bytes(changed)
    (tmp_path / "extra.jpg").write_bytes(photo_bytes(40, 30, 30))
    (tmp_path / "broken.jpg").write_bytes(b"\xff\xd8 not a photo")
    entries = [
        listed("good.jpg", good),
        listed("changed.jpg", b"what the manifest expects"),
        listed("broken.jpg", b"\xff\xd8 not a photo"),
    ]
    run, lines, _ = reader(store, tmp_path, entries)
    assert run.run() == COMPLETE
    assert "broken.jpg couldn't be read." in lines
    assert "changed.jpg doesn't match the manifest. It wasn't read." in lines
    assert "extra.jpg isn't in the manifest. It wasn't read." in lines
    broken = store.files.find_one({"name": "broken.jpg"})
    assert broken["unreadable"] is True
    assert "thumbnail" not in broken
    assert store.files.find_one({"name": "changed.jpg"}) is None


@pytest.mark.stores
def test_a_missing_listed_photo_stops_the_run_before_it_starts(store, tmp_path):
    entries = [listed("gone.jpg", b"x")]
    run, lines, errors = reader(store, tmp_path, entries)
    assert run.run() is None
    assert lines == []
    assert errors == [
        "1 listed photo isn't in media/images: gone.jpg.\n"
        "Run uv run python scripts/get_media.py --kind image first."
    ]
    assert store.runs.count_documents({}) == 0


@pytest.mark.stores
def test_ctrl_c_saves_a_partial_run(store, tmp_path, monkeypatch):
    bodies = {name: photo_bytes(40, 30, shade) for name, shade in (("a.jpg", 10), ("b.jpg", 20))}
    for name, body in bodies.items():
        (tmp_path / name).write_bytes(body)
    entries = [listed(name, body) for name, body in bodies.items()]
    read = images.read

    def stop_at_the_second(kind, body):
        if body == bodies["b.jpg"]:
            raise KeyboardInterrupt
        return read(kind, body)

    monkeypatch.setattr(images, "read", stop_at_the_second)
    run, lines, errors = reader(store, tmp_path, entries)
    with no_ctrl_c_gets_out():
        assert run.run() == PARTIAL
    assert errors == []
    assert lines == [
        "Reading run r0001: 2 photos in media/images.",
        "",
        "The batch is partial. It stopped at b.jpg.",
        "It was stopped by hand.",
        "The next run images reads the photos it didn't finish.",
    ]
    kept = store.runs.find_one({"_id": "r0001"})
    assert (kept["state"], kept["stopped_at"]) == (PARTIAL, {"file": "b.jpg"})

    monkeypatch.undo()
    run, lines, _ = reader(store, tmp_path, entries)
    assert run.run() == COMPLETE
    assert lines[-3] == "all" + " " * 16 + "1 new, 1 seen again"

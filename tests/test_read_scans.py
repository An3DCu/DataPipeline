"""Reading the sample scans into the Compose MongoDB.

`uv run pytest -m stores` runs these tests. A stand-in reads each page. Tesseract isn't
needed. Every expected line is typed by hand.
"""

import hashlib
import io
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from conftest import no_ctrl_c_gets_out
from datapipeline.cli import read_scans
from datapipeline.config import load_settings
from datapipeline.read_scans import ScanReader
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import ocr

pytestmark = pytest.mark.stores

NOW = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
ROOT = Path(__file__).parents[1]
SCANS = ROOT / "samples" / "scans"


def stand_in(image, language):
    """Four words on every page. Italian pages come back at 72.5. The rest come back at 95."""
    confidence = 72.5 if language == "ita" else 95.0
    return ocr.Reading(f"page read with {language}", confidence, 4)


def reader(store, folder, shown="samples/scans", ready=None):
    lines, errors = [], []
    machine = ScanReader(
        store,
        folder,
        shown,
        stand_in,
        ready=ready or (lambda packs: None),
        out=lines.append,
        err=errors.append,
        now=lambda: NOW,
    )
    return machine, lines, errors


def png(width=200, height=100):
    buffer = io.BytesIO()
    Image.new("L", (width, height), 255).save(buffer, format="PNG")
    return buffer.getvalue()


def test_the_seven_samples_give_a_table(store):
    machine, lines, errors = reader(store, SCANS)
    assert machine.run() == COMPLETE
    assert errors == []
    assert lines == [
        "Reading run r0001: 7 scans in samples/scans.",
        "",
        "file                  language  pages  words  confidence  ad",
        "flyer-1-eng.jpg       eng           1      4        95.0  none",
        "flyer-2-deu.jpg       deu           1      4        95.0  none",
        "flyer-3-nld.jpg       nld           1      4        95.0  none",
        "flyer-4-fra.jpg       fra           1      4        95.0  none",
        "flyer-5-pol.jpg       pol           1      4        95.0  none",
        "flyer-6-ita.jpg       ita           1      4        72.5  none",
        "posting-scan-eng.pdf  eng           2      8        95.0  none",
        "all                                 8     32              0 new, 0 seen again",
        "",
        "flyer-6-ita.jpg page 1 has low confidence (72.5).",
        "flyer-1-eng.jpg gave no ad.",
        "flyer-2-deu.jpg gave no ad.",
        "flyer-3-nld.jpg gave no ad.",
        "flyer-4-fra.jpg gave no ad.",
        "flyer-5-pol.jpg gave no ad.",
        "flyer-6-ita.jpg gave no ad.",
        "posting-scan-eng.pdf gave no ad.",
        "",
        "The batch is complete. 1 page had low confidence.",
    ]
    run = store.runs.find_one({"_id": "r0001"})
    assert (run["source"], run["state"]) == ("scan", COMPLETE)


def test_each_scan_is_kept_with_its_hash_language_and_pages(store):
    reader(store, SCANS)[0].run()
    saved = store.files.find_one({"name": "posting-scan-eng.pdf"})
    body = (SCANS / "posting-scan-eng.pdf").read_bytes()
    assert saved["bytes"] == body
    assert saved["sha256"] == hashlib.sha256(body).hexdigest()
    assert (saved["source"], saved["kind"], saved["run"]) == ("scan", "pdf", "r0001")
    assert (saved["language"], saved["unreadable"]) == ("eng", False)
    assert saved["text"] == "page read with eng\n\npage read with eng"
    # The script tilts both pages 1 degree counterclockwise. Deskew turns them back by -1.
    assert saved["pages"] == [
        {
            "number": 1,
            "text": "page read with eng",
            "confidence": 95.0,
            "words": 4,
            "low_confidence": False,
            "deskew_angle": -1.0,
        },
        {
            "number": 2,
            "text": "page read with eng",
            "confidence": 95.0,
            "words": 4,
            "low_confidence": False,
            "deskew_angle": -1.0,
        },
    ]


def test_the_tilted_flyer_keeps_its_angle_and_the_faded_one_its_flag(store):
    reader(store, SCANS)[0].run()
    polish = store.files.find_one({"name": "flyer-5-pol.jpg"})
    italian = store.files.find_one({"name": "flyer-6-ita.jpg"})
    # The script's tilted level turns the Polish flyer 6 degrees.
    assert polish["pages"][0]["deskew_angle"] == -6.0
    assert italian["pages"][0]["low_confidence"] is True


def test_others_broken_big_and_unnamed_files(store, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PIXELS", 100 * 100)
    (tmp_path / "notes.txt").write_text("not a scan", encoding="utf-8")
    (tmp_path / "broken-eng.png").write_bytes(b"not an image")
    (tmp_path / "poster-deu.png").write_bytes(png(200, 100))
    (tmp_path / "capital.png").write_bytes(png(100, 50))
    machine, lines, _ = reader(store, tmp_path, "inbox")
    assert machine.run() == COMPLETE
    assert lines == [
        "Reading run r0001: 3 scans in inbox.",
        "",
        "file               language  pages  words  confidence  ad",
        "capital.png        all six       1      4        95.0  none",
        "all                              1      4              0 new, 0 seen again",
        "",
        "capital.png gave no ad.",
        "broken-eng.png couldn't be read.",
        "poster-deu.png has over 10,000 pixels. It wasn't read.",
        "",
        "The batch is complete. 1 file was skipped (not PNG, JPEG, TIFF or PDF). "
        "1 file couldn't be read. 1 file was too big.",
    ]
    broken = store.files.find_one({"name": "broken-eng.png"})
    assert (broken["unreadable"], broken["text"], broken["pages"]) == (True, None, [])
    assert broken["language"] == "eng"
    unnamed = store.files.find_one({"name": "capital.png"})
    assert unnamed["language"] == "eng+deu+nld+fra+pol+ita"
    assert store.files.find_one({"name": "poster-deu.png"}) is None


def test_a_missing_folder_and_an_empty_one_read_nothing(store, tmp_path):
    machine, lines, _ = reader(store, tmp_path / "nowhere", "nowhere")
    assert machine.run() is None
    assert lines == ["nowhere doesn't exist. Nothing was read."]
    (tmp_path / "notes.txt").write_text("not a scan", encoding="utf-8")
    machine, lines, _ = reader(store, tmp_path, "inbox")
    assert machine.run() is None
    assert lines == ["inbox has no PNG, JPEG, TIFF or PDF files. Nothing was read."]
    assert store.runs.count_documents({}) == 0


def test_a_missing_pack_stops_before_a_run(store):
    asked = []

    def ready(packs):
        asked.append(packs)
        return "tessdata/ is missing the deu pack."

    machine, lines, errors = reader(store, SCANS, ready=ready)
    assert machine.run() is None
    assert asked == [{"eng", "deu", "nld", "fra", "pol", "ita"}]
    assert (lines, errors) == ([], ["tessdata/ is missing the deu pack."])
    assert store.runs.count_documents({}) == 0


def test_tesseract_cmd_pointing_nowhere_stops_before_a_run(store, tmp_path, capsys):
    values = {
        **load_settings(ROOT),
        "TESSERACT_CMD": str(tmp_path / "tesseract.exe"),
    }
    assert read_scans(values, None) == 1
    assert capsys.readouterr().err == (
        f"Tesseract didn't answer at {tmp_path / 'tesseract.exe'}. Check TESSERACT_CMD in .env.\n"
    )
    assert store.runs.count_documents({}) == 0


FLYER = """Planista transportu (K/M)
Zorza Freight
Gdańsk, Polska
Zorza Freight przewozi towary.
Wynagrodzenie: od 7 000 do 8 500 PLN miesięcznie"""


def test_a_scan_gives_an_ad_once_and_then_a_sighting(store, tmp_path):
    (tmp_path / "flyer-pol.png").write_bytes(png())
    lines = []
    for confidence in (95.0, 61.0):
        answer = ocr.Reading(FLYER, confidence, 17)
        lines.clear()
        machine = ScanReader(
            store, tmp_path, "inbox", lambda *_, a=answer: a, out=lines.append, now=lambda: NOW
        )
        assert machine.run() == COMPLETE
        if confidence == 95.0:
            assert lines[2:5] == [
                "file               language  pages  words  confidence  ad",
                "flyer-pol.png      pol           1     17        95.0  new",
                "all                              1     17              1 new, 0 seen again",
            ]
    assert lines[3:5] == [
        "flyer-pol.png      pol           1     17        61.0  again",
        "all                              1     17              0 new, 1 seen again",
    ]
    ad = store.ads.find_one({"_id": "scan:flyer-pol.png"})
    assert (ad["title"], ad["country"]) == ("Planista transportu (K/M)", "pl")
    assert (ad["first_seen"], ad["last_seen"], ad["times_seen"]) == ("r0001", "r0002", 2)
    sightings = ad["trail"]["sightings"]
    assert [sighting.get("low_confidence") for sighting in sightings] == [None, True]
    assert sightings[0]["request"] == {"file": "flyer-pol.png"}
    assert sightings[0]["raw_page"] == store.files.find_one({"run": "r0001"})["_id"]


def test_ctrl_c_saves_a_partial_run(store):
    def stop_at_dutch(image, language):
        if language == "nld":
            raise KeyboardInterrupt
        return stand_in(image, language)

    machine, lines, errors = reader(store, SCANS)
    machine.reader = stop_at_dutch
    with no_ctrl_c_gets_out():
        assert machine.run() == PARTIAL
    assert errors == []
    assert lines == [
        "Reading run r0001: 7 scans in samples/scans.",
        "",
        "The batch is partial. It stopped at flyer-3-nld.jpg.",
        "It was stopped by hand.",
        "The next run scans reads every file again.",
    ]
    run = store.runs.find_one({"_id": "r0001"})
    assert (run["state"], run["stopped_at"]) == (PARTIAL, {"file": "flyer-3-nld.jpg"})
    # The two flyers before it are kept. The one that was cut off isn't.
    assert sorted(kept["name"] for kept in store.files.find()) == [
        "flyer-1-eng.jpg",
        "flyer-2-deu.jpg",
    ]

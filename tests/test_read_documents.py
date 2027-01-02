"""Reading the sample documents into the Compose MongoDB.

`uv run pytest -m stores` runs these tests. Every expected line is typed by hand.
"""

import hashlib
import io
import shutil
from datetime import UTC, datetime
from pathlib import Path

import openpyxl
import pytest

from conftest import no_ctrl_c_gets_out
from datapipeline.read_documents import DocumentReader
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import documents

pytestmark = pytest.mark.stores

NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
SAMPLES = Path(__file__).parents[1] / "samples" / "documents"


def reader(store, folder, shown="samples/documents"):
    lines = []
    machine = DocumentReader(store, folder, shown, out=lines.append, now=lambda: NOW)
    return machine, lines


def test_the_four_samples_give_15_postings(store):
    machine, lines = reader(store, SAMPLES)
    assert machine.run() == COMPLETE
    assert lines == [
        "Reading run r0001: 4 documents in samples/documents.",
        "",
        "file                            postings    new  seen again",
        "kanal-careers-brochure.pdf             3      3           0",
        "nordlicht-data-engineer.pdf            1      1           0",
        "open-roles.xlsx                       10     10           0",
        "zorza-logistics-planner.docx           1      1           0",
        "all                                   15     15           0",
        "",
        "The batch is complete.",
    ]
    run = store.runs.find_one({"_id": "r0001"})
    assert (run["source"], run["state"]) == ("document", COMPLETE)


def test_each_file_is_kept_with_its_bytes_text_and_hash(store):
    reader(store, SAMPLES)[0].run()
    saved = store.files.find_one({"name": "zorza-logistics-planner.docx"})
    body = (SAMPLES / "zorza-logistics-planner.docx").read_bytes()
    assert saved["bytes"] == body
    assert saved["sha256"] == hashlib.sha256(body).hexdigest()
    assert (saved["kind"], saved["size"], saved["run"]) == ("docx", len(body), "r0001")
    assert "Company: Zorza Freight" in saved["text"]


def test_each_posting_is_an_ad_with_its_file_in_the_trail(store):
    reader(store, SAMPLES)[0].run()
    ad = store.ads.find_one({"_id": "document:kanal-careers-brochure.pdf:3"})
    assert (ad["title"], ad["country"], ad["salary_max"]) == ("Support Lead", "nl", 52000.0)
    sighting = ad["trail"]["sightings"][0]
    assert sighting["request"] == {"file": "kanal-careers-brochure.pdf", "posting": 3}
    kept = store.files.find_one({"name": "kanal-careers-brochure.pdf"})
    assert sighting["raw_page"] == kept["_id"]
    assert ad["trail"]["source"] == "document"


def test_reading_again_gives_sightings(store):
    reader(store, SAMPLES)[0].run()
    machine, lines = reader(store, SAMPLES)
    assert machine.run() == COMPLETE
    assert lines[0] == "Reading run r0002: 4 documents in samples/documents."
    assert lines[7] == "all                                   15      0          15"
    ad = store.ads.find_one({"_id": "document:open-roles.xlsx:1"})
    assert ad["times_seen"] == 2


def test_other_and_broken_files_are_skipped_and_counted(store, tmp_path):
    shutil.copy(SAMPLES / "nordlicht-data-engineer.pdf", tmp_path)
    (tmp_path / "notes.txt").write_text("not a posting", encoding="utf-8")
    (tmp_path / "broken.pdf").write_bytes(b"this is not a PDF")
    book = openpyxl.Workbook()
    book.active.append(["Title", "Company", "Pay from", "Pay to", "Midpoint"])
    book.active.append(["Tester", "Acme", 10, 20, "=VLOOKUP(C2, C2:D2, 2)"])
    buffer = io.BytesIO()
    book.save(buffer)
    (tmp_path / "odd.xlsx").write_bytes(buffer.getvalue())

    machine, lines = reader(store, tmp_path, "postings")
    assert machine.run() == COMPLETE
    assert lines[0] == "Reading run r0001: 3 documents in postings."
    assert lines[-3:] == [
        "broken.pdf couldn't be read.",
        "",
        "The batch is complete. 1 file was skipped (not PDF, DOCX or XLSX). "
        "1 file couldn't be read. 1 formula couldn't be worked out.",
    ]
    assert store.files.count_documents({}) == 3
    broken = store.files.find_one({"name": "broken.pdf"})
    assert (broken["text"], broken["unreadable"], broken["bytes"]) == (
        None,
        True,
        b"this is not a PDF",
    )


def test_a_folder_without_documents_reads_nothing(store, tmp_path):
    (tmp_path / "notes.txt").write_text("not a posting", encoding="utf-8")
    machine, lines = reader(store, tmp_path, "postings")
    assert machine.run() is None
    assert lines == ["postings has no PDF, DOCX or XLSX files. Nothing was read."]
    assert store.runs.count_documents({}) == 0


def test_a_missing_folder_reads_nothing(store, tmp_path):
    machine, lines = reader(store, tmp_path / "nowhere", "D:\\postings")
    assert machine.run() is None
    assert lines == ["D:\\postings doesn't exist. Nothing was read."]


def test_a_file_over_the_limit_is_named_and_the_run_finishes(store, tmp_path, monkeypatch):
    shutil.copy(SAMPLES / "nordlicht-data-engineer.pdf", tmp_path)
    shutil.copy(SAMPLES / "zorza-logistics-planner.docx", tmp_path)
    # The limit is lowered so a 33 KB sample counts as too big. The PDF stays under it.
    monkeypatch.setattr("datapipeline.read_documents.MAX_FILE_MB", 0.01)
    machine, lines = reader(store, tmp_path, "postings")
    assert machine.run() == COMPLETE
    assert lines[-3:] == [
        "zorza-logistics-planner.docx is over 0.01 MB. It wasn't read.",
        "",
        "The batch is complete. 1 file was too big.",
    ]
    assert store.files.count_documents({}) == 1
    assert store.runs.find_one({"_id": "r0001"})["state"] == COMPLETE


def test_ctrl_c_saves_a_partial_run(store, monkeypatch):
    read = documents.read

    def stop_at_the_workbook(kind, body):
        if kind == "xlsx":
            raise KeyboardInterrupt
        return read(kind, body)

    monkeypatch.setattr(documents, "read", stop_at_the_workbook)
    machine, lines = reader(store, SAMPLES)
    with no_ctrl_c_gets_out():
        assert machine.run() == PARTIAL
    assert lines == [
        "Reading run r0001: 4 documents in samples/documents.",
        "",
        "The batch is partial. It stopped at open-roles.xlsx.",
        "It was stopped by hand.",
        "The next run documents reads every file again.",
    ]
    run = store.runs.find_one({"_id": "r0001"})
    assert (run["state"], run["stopped_at"]) == (PARTIAL, {"file": "open-roles.xlsx"})
    # The brochure's three ads and the PDF's one were stored before the stop.
    assert store.ads.count_documents({}) == 4

    monkeypatch.undo()
    machine, lines = reader(store, SAMPLES)
    assert machine.run() == COMPLETE
    assert lines[7] == "all                                   15     11           4"

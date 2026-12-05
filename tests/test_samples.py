"""The sample script writes the committed samples again. They hold no date but the fixed one."""

import hashlib
import importlib.util
import zipfile
from pathlib import Path

ROOT = Path(__file__).parents[1]
SAMPLES = ROOT / "samples" / "documents"
NAMES = [
    "kanal-careers-brochure.pdf",
    "nordlicht-data-engineer.pdf",
    "open-roles.xlsx",
    "zorza-logistics-planner.docx",
]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "make_samples", ROOT / "scripts" / "make_samples.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def zip_parts(path):
    with zipfile.ZipFile(path) as archive:
        return {info.filename: archive.read(info.filename) for info in archive.infolist()}


def test_the_script_writes_the_committed_samples_again(tmp_path):
    # PDFs aren't compressed, so their bytes match on any machine. A zip's compressed bytes
    # depend on the zlib build, so each part inside is compared instead.
    script = load_script()
    script.OUT = tmp_path
    script.main()
    assert sorted(path.name for path in tmp_path.iterdir()) == NAMES
    for name in NAMES:
        if name.endswith(".pdf"):
            assert digest(tmp_path / name) == digest(SAMPLES / name), name
        else:
            assert zip_parts(tmp_path / name) == zip_parts(SAMPLES / name), name


def test_the_pdfs_carry_only_the_fixed_date():
    for name in ("kanal-careers-brochure.pdf", "nordlicht-data-engineer.pdf"):
        data = (SAMPLES / name).read_bytes()
        assert data.count(b"/CreationDate") == 1
        assert b"/CreationDate (D:19800101000000Z)" in data
        assert b"/ModDate" not in data


def test_the_office_files_carry_no_dates_and_the_fixed_zip_time():
    for name in ("open-roles.xlsx", "zorza-logistics-planner.docx"):
        with zipfile.ZipFile(SAMPLES / name) as archive:
            assert {info.date_time for info in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}
            core = archive.read("docProps/core.xml").decode("utf-8")
        assert "dcterms:created" not in core
        assert "dcterms:modified" not in core
        assert "DataPipeline sample" in core


def test_the_samples_are_binary_to_git():
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    for pattern in ("*.pdf binary", "*.docx binary", "*.xlsx binary"):
        assert pattern in attributes


def test_the_samples_hold_no_image():
    for name in ("open-roles.xlsx", "zorza-logistics-planner.docx"):
        with zipfile.ZipFile(SAMPLES / name) as archive:
            pictures = [
                part
                for part in archive.namelist()
                if part.lower().endswith((".jpeg", ".jpg", ".png", ".gif", ".bmp"))
            ]
        assert pictures == [], name


def test_openpyxl_reads_spreadsheets_through_defusedxml():
    import openpyxl.xml

    assert openpyxl.xml.DEFUSEDXML is True

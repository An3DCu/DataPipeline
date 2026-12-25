"""Tesseract reads drawn text. `uv run pytest -m ocr` runs these tests.

They need Tesseract on PATH or in TESSERACT_CMD. They need the packs in tessdata/ too.
Every expected word is the text the script drew. None comes from Tesseract's own output.
"""

import difflib
import importlib.util
import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from datapipeline.config import TESSDATA, load_settings, tesseract_command
from datapipeline.sources import ocr, scan_ads

pytestmark = pytest.mark.ocr

ROOT = Path(__file__).parents[1]
SCANS = ROOT / "samples" / "scans"
FONT = str(ROOT / "samples" / "fonts" / "NotoSans-Regular.ttf")


@pytest.fixture(scope="module", autouse=True)
def tesseract():
    command = tesseract_command(load_settings(ROOT))
    ocr.use_tesseract(command, ROOT / TESSDATA)
    assert ocr.tesseract_answers(command)


def load_script():
    spec = importlib.util.spec_from_file_location("make_scans", ROOT / "scripts" / "make_scans.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def share_of_words_found(drawn, read):
    """The share of drawn words Tesseract found in their drawn order."""
    drawn_words, read_words = drawn.split(), read.split()
    matcher = difflib.SequenceMatcher(None, drawn_words, read_words, autojunk=False)
    return sum(block.size for block in matcher.get_matching_blocks()) / len(drawn_words)


def png(image):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_tesseract_reads_a_drawn_tilted_page():
    lines = ["Data Engineer", "Nordlicht Analytics", "Hamburg, Germany", "Full time, permanent"]
    page = Image.new("L", (1240, 874), 255)
    pen = ImageDraw.Draw(page)
    for row, line in enumerate(lines):
        pen.text((110, 120 + row * 80), line, font=ImageFont.truetype(FONT, 40), fill=0)
    tilted = page.rotate(4, resample=Image.Resampling.BICUBIC, fillcolor=255)
    [read] = ocr.read("png", png(tilted), "eng", ocr.tesseract_page)
    assert read.text.split("\n") == lines
    assert read.words == 9
    assert read.deskew_angle == -4.0
    assert read.confidence > 90
    assert read.low_confidence is False


def test_a_blank_page_has_no_words_and_is_low():
    [read] = ocr.read("png", png(Image.new("L", (600, 400), 255)), "eng", ocr.tesseract_page)
    assert (read.text, read.words, read.confidence, read.low_confidence) == ("", 0, 0.0, True)


@pytest.mark.parametrize(
    "name",
    [
        "flyer-1-eng.jpg",
        "flyer-2-deu.jpg",
        "flyer-3-nld.jpg",
        "flyer-4-fra.jpg",
        "flyer-5-pol.jpg",
        "posting-scan-eng.pdf",
    ],
)
def test_each_sample_reads_every_drawn_word(name):
    path = SCANS / name
    language = ocr.language_for(name)
    pages = ocr.read(ocr.KINDS[path.suffix], path.read_bytes(), language, ocr.tesseract_page)
    read = " ".join(page.text for page in pages)
    assert share_of_words_found(load_script().text_of(name), read) == 1
    assert all(not page.low_confidence for page in pages)


def test_the_faded_flyer_reads_most_words_without_a_flag():
    # On Tesseract 5.4.0 it read 35 of 38 words at confidence 84.8. Five seeds read
    # 0.921 to 0.974 of the words.
    path = SCANS / "flyer-6-ita.jpg"
    [page] = ocr.read("jpeg", path.read_bytes(), "ita", ocr.tesseract_page)
    assert share_of_words_found(load_script().text_of(path.name), page.text) >= 0.85
    assert page.low_confidence is False


def test_all_six_packs_read_a_flyer_without_a_code():
    path = SCANS / "flyer-1-eng.jpg"
    [page] = ocr.read("jpeg", path.read_bytes(), ocr.ALL_LANGUAGES, ocr.tesseract_page)
    assert share_of_words_found(load_script().text_of(path.name), page.text) == 1


def test_pdf_pages_render_and_read_in_order():
    path = SCANS / "posting-scan-eng.pdf"
    pages = ocr.read("pdf", path.read_bytes(), "eng", ocr.tesseract_page)
    assert [page.number for page in pages] == [1, 2]
    assert pages[0].text.startswith("Customer Success Manager")
    assert pages[1].text.startswith("What you bring")


# The pay each sample's line states. It was worked out from the line in make_scans.py.
SAMPLE_PAY = {
    "flyer-1-eng.jpg": (30000.0, 34000.0, "GBP", "year"),
    "flyer-2-deu.jpg": (1400.0, 1700.0, "EUR", "month"),
    "flyer-3-nld.jpg": (3800.0, 4600.0, "EUR", "month"),
    "flyer-4-fra.jpg": (36000.0, 42000.0, "EUR", "year"),
    "flyer-5-pol.jpg": (7000.0, 8500.0, "PLN", "month"),
    "flyer-6-ita.jpg": (34000.0, 40000.0, "EUR", "year"),
    "posting-scan-eng.pdf": (70000.0, 85000.0, "USD", "year"),
}


@pytest.mark.parametrize("name", SAMPLE_PAY)
def test_each_sample_scan_gives_its_ad(name):
    script = load_script()
    drawn = script.FLYERS[name][2] if name in script.FLYERS else script.POSTING_PAGES[0]
    kind, language = ocr.KINDS[Path(name).suffix], ocr.language_for(name)
    pages = ocr.read(kind, (SCANS / name).read_bytes(), language, ocr.tesseract_page)
    ad = scan_ads.ad_from_text("\n\n".join(page.text for page in pages), name)
    assert [ad["title"], ad["company"], ad["location"]] == drawn[:3]
    pay = tuple(ad[field] for field in ("salary_min", "salary_max", "currency", "salary_period"))
    assert pay == SAMPLE_PAY[name]

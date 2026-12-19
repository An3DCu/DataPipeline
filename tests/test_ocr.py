"""The OCR steps around Tesseract. Every image here is drawn in the test. No test runs Tesseract."""

import io
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from datapipeline.sources import ocr

FONT = str(Path(__file__).parents[1] / "samples" / "fonts" / "NotoSans-Regular.ttf")


def lined_page(tilt=0.0, size=(1240, 874)):
    """Six lines of text. They're turned counterclockwise by tilt degrees."""
    page = Image.new("L", size, 255)
    pen = ImageDraw.Draw(page)
    face = ImageFont.truetype(FONT, 34)
    for row in range(6):
        pen.text((110, 120 + row * 70), "Data Analyst in Hamburg, full time", font=face, fill=0)
    return page.rotate(tilt, resample=Image.Resampling.BICUBIC, fillcolor=255)


def encoded(image, kind, **options):
    buffer = io.BytesIO()
    image.save(buffer, format=kind, **options)
    return buffer.getvalue()


def data(*words):
    """Tesseract's word table. Each word is (text, confidence, line)."""
    table = {"text": [], "conf": [], "block_num": [], "par_num": [], "line_num": []}
    for text, confidence, line in words:
        table["text"].append(text)
        table["conf"].append(confidence)
        table["block_num"].append(1)
        table["par_num"].append(1)
        table["line_num"].append(line)
    return table


def fixed_reader(confidence=95.0, words=3):
    def reader(image, language):
        return ocr.Reading(f"read with {language}", confidence, words)

    return reader


@pytest.mark.parametrize(
    ("name", "language"),
    [
        ("flyer-2-deu.jpg", "deu"),
        ("flyer-2-DEU.jpg", "deu"),
        ("scan-of-poster-ita.pdf", "ita"),
        ("capital.png", ocr.ALL_LANGUAGES),
        ("deu.png", ocr.ALL_LANGUAGES),
        ("flyer-deu-2.png", ocr.ALL_LANGUAGES),
        ("flyer-esp.png", ocr.ALL_LANGUAGES),
    ],
)
def test_the_last_part_after_a_hyphen_picks_the_pack(name, language):
    assert ocr.language_for(name) == language


def test_all_six_packs_read_together():
    assert ocr.ALL_LANGUAGES == "eng+deu+nld+fra+pol+ita"
    assert ocr.packs_for(ocr.ALL_LANGUAGES) == ["eng", "deu", "nld", "fra", "pol", "ita"]


def test_words_join_by_line_and_the_confidence_is_their_mean():
    table = data(
        ("", -1, 0),
        ("Data", 96, 1),
        ("Analyst", 90, 1),
        ("Hamburg", 87, 2),
        ("  ", 95, 2),
    )
    assert ocr.reading_from_data(table) == ocr.Reading("Data Analyst\nHamburg", 91.0, 3)


def test_a_page_without_words_has_confidence_0():
    assert ocr.reading_from_data(data(("", -1, 0))) == ocr.Reading("", 0.0, 0)


def test_otsu_splits_ink_from_paper():
    page = Image.new("L", (100, 100), 220)
    ImageDraw.Draw(page).rectangle((10, 10, 40, 40), fill=30)
    assert 30 <= ocr.otsu(page) < 220


@pytest.mark.parametrize("tilt", [0.0, 1.0, 3.0, -4.5, 6.0])
def test_deskew_finds_the_tilt(tilt):
    _, angle = ocr.deskew(lined_page(tilt))
    assert angle == pytest.approx(-tilt, abs=0.25)


def test_a_level_page_is_left_as_it_is():
    page = lined_page()
    straight, angle = ocr.deskew(page)
    assert (straight, angle) == (page, 0.0)


def test_each_page_is_straightened_read_and_flagged():
    body = encoded(lined_page(3.0), "PNG")
    [page] = ocr.read("png", body, "deu", fixed_reader(confidence=79.9))
    assert page == ocr.Page(1, "read with deu", 79.9, 3, True, -3.0)
    assert page.as_dict() == {
        "number": 1,
        "text": "read with deu",
        "confidence": 79.9,
        "words": 3,
        "low_confidence": True,
        "deskew_angle": -3.0,
    }


def test_the_flag_follows_the_stored_number():
    # 79.95 and 79.97 average 79.96. That's stored as 80.0. The flag agrees with 80.0.
    reading = ocr.reading_from_data(data(("Data", 79.95, 1), ("Analyst", 79.97, 1)))
    assert reading.confidence == 80.0

    def reader(image, language):
        return reading

    [page] = ocr.read("png", encoded(lined_page(), "PNG"), "eng", reader)
    assert (page.confidence, page.low_confidence) == (80.0, False)


def test_a_file_with_no_page_raises(monkeypatch):
    monkeypatch.setattr(ocr, "page_images", lambda kind, body: iter([]))
    with pytest.raises(ocr.NoPages):
        ocr.read("pdf", b"%PDF", "eng", fixed_reader())


def test_a_page_at_80_is_not_low():
    body = encoded(lined_page(), "PNG")
    [page] = ocr.read("png", body, "eng", fixed_reader(confidence=80.0))
    assert page.low_confidence is False


def test_every_tiff_frame_is_a_page():
    frames = [lined_page(), Image.new("L", (300, 200), 255)]
    body = encoded(frames[0], "TIFF", save_all=True, append_images=frames[1:])
    pages = list(ocr.page_images("tiff", body))
    assert [page.size for page in pages] == [(1240, 874), (300, 200)]
    assert {page.mode for page in pages} == {"L"}


def test_a_tiff_over_the_page_limit_is_too_big(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PAGES", 2)
    frame = Image.new("L", (50, 50), 255)
    body = encoded(frame, "TIFF", save_all=True, append_images=[frame, frame])
    with pytest.raises(ocr.TooBig, match="^has over 2 pages$"):
        ocr.page_images("tiff", body)


def test_an_image_over_the_pixel_limit_is_too_big(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PIXELS", 10_000)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    body = encoded(Image.new("L", (101, 100), 255), "PNG")
    with pytest.raises(ocr.TooBig, match="^has over 10,000 pixels$"):
        ocr.page_images("png", body)


def test_the_pixel_limit_is_pillows_own():
    assert ocr.MAX_PIXELS == Image.MAX_IMAGE_PIXELS == 89_478_485


def test_pdf_pages_render_at_300_dpi():
    pages = [Image.new("L", (1240, 1754), 255), Image.new("L", (1240, 1754), 255)]
    body = encoded(pages[0], "PDF", save_all=True, append_images=pages[1:], resolution=150)
    rendered = list(ocr.page_images("pdf", body))
    # 1240 by 1754 pixels at 150 dpi is 2480 by 3508 at 300 dpi. PDFium may round up a pixel.
    for page in rendered:
        assert abs(page.width - 2480) <= 1
        assert abs(page.height - 3508) <= 1
    assert {page.mode for page in rendered} == {"L"}


def test_a_pdf_over_the_page_limit_is_too_big(monkeypatch):
    monkeypatch.setattr(ocr, "MAX_PAGES", 1)
    page = Image.new("L", (100, 100), 255)
    body = encoded(page, "PDF", save_all=True, append_images=[page])
    with pytest.raises(ocr.TooBig, match="^has over 1 pages$"):
        ocr.page_images("pdf", body)


def test_a_huge_pdf_page_is_too_big_before_it_renders(monkeypatch):
    # A 100 pixel page at 10 dpi is 10 inches wide. That's 3,000 pixels at 300 dpi.
    monkeypatch.setattr(ocr, "MAX_PIXELS", 3000 * 3000 - 1)
    body = encoded(Image.new("L", (100, 100), 255), "PDF", resolution=10)
    with pytest.raises(ocr.TooBig, match="^has a page over 8,999,999 pixels at 300 dpi$"):
        ocr.page_images("pdf", body)


def test_a_program_that_is_not_tesseract_does_not_answer(tmp_path):
    assert ocr.tesseract_answers(str(tmp_path / "nothing-here.exe")) is False
    assert ocr.tesseract_answers(sys.executable) is False


def test_use_tesseract_points_at_the_packs(monkeypatch, tmp_path):
    # setenv first. The test then puts back what was there before.
    # With nothing there before, it removes the setting.
    monkeypatch.setenv("TESSDATA_PREFIX", "before")
    monkeypatch.setattr(ocr.pytesseract.pytesseract, "tesseract_cmd", "tesseract")
    ocr.use_tesseract("C:/Tools/tesseract.exe", tmp_path)
    assert ocr.pytesseract.pytesseract.tesseract_cmd == "C:/Tools/tesseract.exe"
    assert ocr.os.environ["TESSDATA_PREFIX"] == str(tmp_path)

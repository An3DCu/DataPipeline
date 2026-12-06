"""The sample scans. The script draws them again within a JPEG library's rounding.

They hold no EXIF, comment or color profile. The PDF holds no text and only the fixed date.
"""

import importlib.util
import io
from pathlib import Path

import pdfplumber
from PIL import Image, ImageChops

ROOT = Path(__file__).parents[1]
SCANS = ROOT / "samples" / "scans"
NAMES = [
    "flyer-1-eng.jpg",
    "flyer-2-deu.jpg",
    "flyer-3-nld.jpg",
    "flyer-4-fra.jpg",
    "flyer-5-pol.jpg",
    "flyer-6-ita.jpg",
    "posting-scan-eng.pdf",
]
# JPEG markers a sample must not carry. APP1 holds EXIF or XMP. APP2 holds a color profile.
APP1, APP2, COMMENT = b"\xff\xe1", b"\xff\xe2", b"\xff\xfe"


def load_script():
    spec = importlib.util.spec_from_file_location("make_scans", ROOT / "scripts" / "make_scans.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def markers(body):
    """The marker of every JPEG segment before the image data."""
    found, at = [], 2
    while at < len(body) and body[at] == 0xFF:
        marker = body[at : at + 2]
        found.append(marker)
        if marker == b"\xff\xda":
            break
        at += 2 + int.from_bytes(body[at + 2 : at + 4], "big")
    return found


def pdf_images(path):
    """The page images inside a PDF. Each one is a JPEG."""
    with pdfplumber.open(path) as pdf:
        streams = [image["stream"].get_data() for page in pdf.pages for image in page.images]
    return [Image.open(io.BytesIO(body)) for body in streams]


def far_apart(first, second):
    """How many pixels differ by more than 8 gray levels."""
    return sum(ImageChops.difference(first, second).histogram()[9:])


def test_the_folder_holds_the_seven_samples():
    assert sorted(path.name for path in SCANS.iterdir()) == NAMES


def test_the_script_draws_the_committed_samples_again(tmp_path):
    # JPEG bytes can differ between JPEG libraries. The pixels match once the text layout is fixed.
    # Raqm's layout moved 38,103 pixels of flyer 1. One changed word moves about 2,500.
    script = load_script()
    script.OUT = tmp_path
    script.main()
    assert sorted(path.name for path in tmp_path.iterdir()) == NAMES
    for name in NAMES[:6]:
        drawn = Image.open(tmp_path / name)
        kept = Image.open(SCANS / name)
        assert far_apart(drawn, kept) == 0, name
    drawn_pages = pdf_images(tmp_path / "posting-scan-eng.pdf")
    kept_pages = pdf_images(SCANS / "posting-scan-eng.pdf")
    assert len(drawn_pages) == len(kept_pages) == 2
    for drawn, kept in zip(drawn_pages, kept_pages, strict=True):
        assert far_apart(drawn, kept) == 0


def test_one_changed_word_fails_the_redraw_check():
    script = load_script()
    level, seed, lines = script.FLYERS["flyer-1-eng.jpg"]
    changed = [line.replace("Python", "Pythen") for line in lines]
    script.FLYERS["flyer-1-eng.jpg"] = (level, seed, changed)
    drawn = Image.open(io.BytesIO(script.jpeg_bytes(script.flyer_image("flyer-1-eng.jpg"))))
    assert far_apart(drawn, Image.open(SCANS / "flyer-1-eng.jpg")) > 1000


def test_the_flyers_are_a5_grayscale_jpegs_at_150_dpi():
    for name in NAMES[:6]:
        image = Image.open(SCANS / name)
        assert (image.format, image.mode, image.size) == ("JPEG", "L", (1240, 874)), name
        assert image.info["dpi"] == (150, 150), name


def test_the_flyers_hold_no_exif_comment_or_color_profile():
    for name in NAMES[:6]:
        body = (SCANS / name).read_bytes()
        found = markers(body)
        assert APP1 not in found, name
        assert APP2 not in found, name
        assert COMMENT not in found, name
        assert not Image.open(SCANS / name).getexif(), name


def test_the_pdf_has_two_pages_and_no_text():
    with pdfplumber.open(SCANS / "posting-scan-eng.pdf") as pdf:
        assert len(pdf.pages) == 2
        assert [page.extract_text() for page in pdf.pages] == ["", ""]
        assert [len(page.images) for page in pdf.pages] == [1, 1]


def test_the_pdf_carries_only_the_fixed_date():
    data = (SCANS / "posting-scan-eng.pdf").read_bytes()
    assert data.count(b"/CreationDate") == 1
    assert b"/CreationDate (D:19800101000000Z)" in data
    assert b"/ModDate (D:19800101000000Z)" in data
    for key in (b"/Author", b"/Creator", b"/Producer", b"/Title"):
        assert key not in data


def test_the_pdf_pages_hold_no_exif():
    with pdfplumber.open(SCANS / "posting-scan-eng.pdf") as pdf:
        streams = [image["stream"].get_data() for page in pdf.pages for image in page.images]
    for body in streams:
        assert APP1 not in markers(body)


def test_every_letter_drawn_is_in_the_font():
    from fontTools.ttLib import TTFont

    script = load_script()
    covered = TTFont(script.FONT).getBestCmap()
    for name in NAMES:
        missing = {letter for letter in script.text_of(name) if ord(letter) not in covered}
        assert missing == set(), name


def test_the_samples_are_binary_to_git():
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    for pattern in ("*.jpg binary", "*.pdf binary", "*.ttf binary"):
        assert pattern in attributes


def test_no_sample_text_says_we_or_our():
    script = load_script()
    banned = {"we", "our", "wir", "unser", "wij", "ons", "nous", "notre", "my", "nasz", "noi"}
    for name in NAMES:
        words = {word.strip(".,:()").lower() for word in script.text_of(name).split()}
        assert words & banned == set(), name

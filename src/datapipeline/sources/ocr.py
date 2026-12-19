"""Reads scanned job postings with Tesseract.

Each page is straightened first. Tesseract then thresholds it with its Sauvola method.
"""

import io
import os
import subprocess
import warnings
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pypdfium2
import pytesseract
from PIL import Image

SOURCE = "scan"
KINDS = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".tif": "tiff",
    ".tiff": "tiff",
    ".pdf": "pdf",
}
LANGUAGES = ("eng", "deu", "nld", "fra", "pol", "ita")
# A file whose name holds none of the six codes reads with all six packs at once.
ALL_LANGUAGES = "+".join(LANGUAGES)

# A page under this confidence is flagged. It's stored all the same.
LOW_CONFIDENCE = 80
MAX_PAGES = 20
# Pillow's own limit. Over it Pillow warns that an image may be a decompression bomb.
MAX_PIXELS = Image.MAX_IMAGE_PIXELS
PDF_DPI = 300
# Deskew tries every angle from -10 to 10 degrees in quarter steps.
DESKEW_LIMIT = 10
DESKEW_STEPS_PER_DEGREE = 4
# Page mode 3 finds columns and blocks itself. thresholding_method=2 is Sauvola.
TESSERACT_CONFIG = "--psm 3 -c thresholding_method=2"


class TooBig(Exception):
    """A file over a limit. The message names the limit. 'has over 20 pages' is one."""


class NoPages(Exception):
    """A file that opened but held no page. The stage counts it as a file it couldn't read."""


@dataclass
class Page:
    number: int
    text: str
    confidence: float
    words: int
    low_confidence: bool
    # The degrees the page was turned counterclockwise to straighten it.
    # A page drawn 6 degrees counterclockwise gets -6.0.
    deskew_angle: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Reading:
    """What Tesseract made of one page."""

    text: str
    confidence: float
    words: int


PageReader = Callable[[Image.Image, str], Reading]


def language_for(name: str) -> str:
    """The pack a file reads with. It's the last part of the name after a hyphen."""
    stem = Path(name).stem
    if "-" not in stem:
        return ALL_LANGUAGES
    code = stem.rsplit("-", 1)[1].lower()
    return code if code in LANGUAGES else ALL_LANGUAGES


def packs_for(language: str) -> list[str]:
    return language.split("+")


def page_images(kind: str, body: bytes) -> Iterator[Image.Image]:
    """Every page of a file as a grayscale image. Pages come out one at a time.

    Every limit is checked before the first page comes out. A file over one raises TooBig.
    """
    if kind == "pdf":
        return _pdf_pages(body)
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            image = Image.open(io.BytesIO(body))
        except Image.DecompressionBombWarning, Image.DecompressionBombError:
            raise TooBig(f"has over {MAX_PIXELS:,} pixels") from None
    frames = getattr(image, "n_frames", 1)
    if frames > MAX_PAGES:
        raise TooBig(f"has over {MAX_PAGES} pages")
    for frame in range(frames):
        image.seek(frame)
        if image.width * image.height > MAX_PIXELS:
            raise TooBig(f"has over {MAX_PIXELS:,} pixels")
    return _frames(image, frames)


def _frames(image: Image.Image, frames: int) -> Iterator[Image.Image]:
    for frame in range(frames):
        image.seek(frame)
        yield image.convert("L")


def _pdf_pages(body: bytes) -> Iterator[Image.Image]:
    document = pypdfium2.PdfDocument(body)
    scale = PDF_DPI / 72
    try:
        if len(document) > MAX_PAGES:
            raise TooBig(f"has over {MAX_PAGES} pages")
        for index in range(len(document)):
            width, height = document[index].get_size()
            if width * scale * height * scale > MAX_PIXELS:
                raise TooBig(f"has a page over {MAX_PIXELS:,} pixels at {PDF_DPI} dpi")
    except TooBig:
        document.close()
        raise
    return _rendered(document, scale)


def _rendered(document: pypdfium2.PdfDocument, scale: float) -> Iterator[Image.Image]:
    try:
        for index in range(len(document)):
            yield document[index].render(scale=scale, grayscale=True).to_pil().convert("L")
    finally:
        document.close()


def otsu(image: Image.Image) -> int:
    """The gray level that splits the page best into ink and paper (Otsu's method)."""
    histogram = image.histogram()
    total = sum(histogram)
    weighted_total = sum(level * count for level, count in enumerate(histogram))
    best, threshold, below, weighted_below = 0.0, 128, 0, 0
    for level, count in enumerate(histogram):
        below += count
        if below in (0, total):
            continue
        weighted_below += level * count
        mean_below = weighted_below / below
        mean_above = (weighted_total - weighted_below) / (total - below)
        between = below * (total - below) * (mean_below - mean_above) ** 2
        if between > best:
            best, threshold = between, level
    return threshold


def deskew(image: Image.Image) -> tuple[Image.Image, float]:
    """The page turned until its lines run level. The angle it was turned by comes too.

    Each angle is tried on a quarter-size copy with the ink in white. Level lines give rows
    that swing hardest between ink and gaps.
    """
    small = image.resize((max(1, image.width // 4), max(1, image.height // 4)))
    threshold = otsu(small)
    small = small.point(lambda value: 255 if value < threshold else 0)
    best_angle, best_score = 0.0, -1
    limit = DESKEW_LIMIT * DESKEW_STEPS_PER_DEGREE
    for step in range(-limit, limit + 1):
        angle = step / DESKEW_STEPS_PER_DEGREE
        turned = small.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=0)
        width, data = turned.width, turned.tobytes()
        rows = [sum(data[y * width : (y + 1) * width]) for y in range(turned.height)]
        score = sum((rows[y + 1] - rows[y]) ** 2 for y in range(len(rows) - 1))
        # A tie keeps the angle nearest zero.
        if score > best_score or (score == best_score and abs(angle) < abs(best_angle)):
            best_angle, best_score = angle, score
    if best_angle == 0:
        return image, 0.0
    turned = image.rotate(best_angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
    return turned, best_angle


def reading_from_data(data: dict[str, list[Any]]) -> Reading:
    """Tesseract's word table as text, the mean word confidence and the word count.

    Rows that aren't words carry a confidence of -1. A page with no words gets 0.
    """
    lines: dict[tuple[int, int, int], list[str]] = {}
    scores = []
    for index, word in enumerate(data["text"]):
        confidence = float(data["conf"][index])
        if confidence < 0 or not str(word).strip():
            continue
        key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
        lines.setdefault(key, []).append(str(word).strip())
        scores.append(confidence)
    text = "\n".join(" ".join(words) for words in lines.values())
    confidence = round(sum(scores) / len(scores), 1) if scores else 0.0
    return Reading(text, confidence, len(scores))


def tesseract_page(image: Image.Image, language: str) -> Reading:
    """One page through Tesseract. use_tesseract must run first."""
    data = pytesseract.image_to_data(
        image, lang=language, config=TESSERACT_CONFIG, output_type=pytesseract.Output.DICT
    )
    return reading_from_data(data)


def use_tesseract(command: str, tessdata: Path) -> None:
    """Points pytesseract at the program and at the packs.

    The packs go through TESSDATA_PREFIX. pytesseract can't pass a --tessdata-dir path that
    holds spaces on Windows.
    """
    pytesseract.pytesseract.tesseract_cmd = command
    os.environ["TESSDATA_PREFIX"] = str(tessdata)


def tesseract_answers(command: str) -> bool:
    """Whether the program answers --version as Tesseract.

    pytesseract's own check keeps its first answer and ends Python on output it can't parse.
    """
    try:
        # The command is the user's own TESSERACT_CMD or the tesseract on PATH.
        result = subprocess.run(  # noqa: S603
            [command, "--version"], capture_output=True, timeout=30, check=False
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    # Tesseract 5 writes its version to stdout. Older builds wrote it to stderr.
    output = (result.stdout or result.stderr).lower()
    return result.returncode == 0 and output.startswith(b"tesseract")


def read(kind: str, body: bytes, language: str, reader: PageReader) -> list[Page]:
    """Every page of one file. Each is straightened and read."""
    pages = []
    for number, image in enumerate(page_images(kind, body), start=1):
        straight, angle = deskew(image)
        reading = reader(straight, language)
        low = reading.confidence < LOW_CONFIDENCE
        pages.append(Page(number, reading.text, reading.confidence, reading.words, low, angle))
    if not pages:
        raise NoPages
    return pages

"""Writes the seven sample scans in samples/scans/.

Six flyers are in six languages. One posting is a two-page PDF with no text layer.
Every company in them is made up. No person, email or phone number appears.
Each page is roughened to look scanned with tilt, noise, gray paper and soft edges.
`uv run python scripts/make_scans.py` writes them. A fixed seed per page gives the same pixels
every time. JPEG bytes can differ between JPEG libraries.
"""

import io
import random
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "samples" / "scans"
FONT = ROOT / "samples" / "fonts" / "NotoSans-Regular.ttf"

# A5 landscape and A4 portrait at 150 dpi.
FLYER_SIZE = (1240, 874)
PAGE_SIZE = (1240, 1754)
DPI = 150
MARGIN = 110
TOP = 100
JPEG_QUALITY = 85
# Every sample file carries 1 January 1980 as its date.
FIXED_DATE = time.gmtime(315532800)

# How rough each page looks. Ink and paper are gray levels. 0 is black and 255 is white.
LEVELS = {
    "light": {"tilt": 1.0, "noise": 10, "paper": 235, "ink": 0, "blur": 0.6},
    "medium": {"tilt": 1.8, "noise": 18, "paper": 225, "ink": 0, "blur": 0.6},
    "heavy": {"tilt": 3.0, "noise": 28, "paper": 210, "ink": 0, "blur": 0.6},
    "tilted": {"tilt": 6.0, "noise": 18, "paper": 225, "ink": 0, "blur": 0.6},
    "faded": {"tilt": 2.5, "noise": 35, "paper": 200, "ink": 90, "blur": 0.6},
}

# Each flyer has a level, a seed and its lines. The first three lines are the title, the
# company and the place.
FLYERS = {
    "flyer-1-eng.jpg": ("light", 1, [
        "Junior Data Analyst",
        "Thamesbrook Studio",
        "London, United Kingdom",
        "Thamesbrook Studio makes short films for brands. You will track how each film "
        "performs and build weekly reports in Python and SQL.",
        "Salary: GBP 30,000 to 34,000 a year",
        "Contract: full time, permanent",
    ]),
    "flyer-2-deu.jpg": ("light", 2, [
        "Werkstudent Datenanalyse (m/w/d)",
        "Nordlicht Analytics",
        "Hamburg, Deutschland",
        "Nordlicht Analytics sucht Verstärkung für die Datenanalyse. Du baust Berichte mit "
        "Python und SQL und prüfst Daten aus Häfen.",
        "Gehalt: EUR 1.400 bis 1.700 im Monat",
        "Vertrag: Teilzeit, befristet",
    ]),
    "flyer-3-nld.jpg": ("medium", 3, [
        "Data-engineer (m/v/x)",
        "Kanal Werks",
        "Amsterdam, Nederland",
        "Kanal Werks bouwt boekingssoftware voor het stadsvervoer. Je zet datastromen op in "
        "Python en houdt de ritgegevens schoon.",
        "Salaris: EUR 3.800 tot 4.600 per maand",
        "Contract: voltijd, vast",
    ]),
    "flyer-4-fra.jpg": ("heavy", 4, [
        "Analyste de données (H/F)",
        "Atelier Vellane",
        "Lyon, France",
        "Atelier Vellane conçoit des affiches et des emballages. Vous suivrez les ventes de "
        "chaque collection et préparerez des rapports avec Python et Excel.",
        "Salaire : 36 000 à 42 000 EUR par an",
        "Contrat : CDI, temps plein",
    ]),
    "flyer-5-pol.jpg": ("tilted", 5, [
        "Planista transportu (K/M)",
        "Zorza Freight",
        "Gdańsk, Polska",
        "Zorza Freight przewozi towary między Polską a Niemcami. Będziesz planować trasy i "
        "sprawdzać dane o dostawach w Excelu.",
        "Wynagrodzenie: od 7 000 do 8 500 PLN miesięcznie",
        "Umowa: pełny etat, na czas nieokreślony",
    ]),
    "flyer-6-ita.jpg": ("faded", 6, [
        "Sviluppatore backend (m/f)",
        "Lagunare Software",
        "Venezia, Italia",
        "Lagunare Software crea app per prenotare i traghetti. Scriverai servizi in Java e "
        "curerai le API delle prenotazioni.",
        "Stipendio: da 34.000 a 40.000 EUR all'anno",
        "Contratto: tempo pieno, a tempo indeterminato",
    ]),
}  # fmt: skip

# The PDF's two pages. The second page starts with its heading.
POSTING_NAME = "posting-scan-eng.pdf"
POSTING_LEVEL = "light"
POSTING_SEEDS = (7, 8)
POSTING_PAGES = [
    [
        "Customer Success Manager",
        "Prairie Ledger",
        "Kansas City, United States",
        "Prairie Ledger builds accounting software for small farms. You will help each new farm "
        "set up its books. You will run training calls and write help pages.",
    ],
    [
        "What you bring",
        "Two years in customer support.",
        "Some bookkeeping.",
        "Clear writing.",
        "Salary: USD 70,000 to 85,000 a year",
        "Contract: full time, permanent",
        "Apply on the Prairie Ledger careers page.",
    ],
]

TITLE_SIZE = 56
HEADING_SIZE = 48
NAME_SIZE = 40
BODY_SIZE = 34
GAP = 20
# A line longer than this many characters is a paragraph. It wraps and a gap follows it.
PARAGRAPH = 60


def font(size: int) -> ImageFont.FreeTypeFont:
    """Noto Sans with Pillow's basic layout.

    Pillow switches to Raqm when the system has FriBiDi. Raqm places letters differently.
    """
    return ImageFont.truetype(str(FONT), size, layout_engine=ImageFont.Layout.BASIC)


def wrap(text: str, size: int, width: int) -> list[str]:
    """The words of text in lines no wider than width pixels."""
    face = font(size)
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if face.getlength(trial) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    lines.append(line)
    return lines


def layout(lines: list[str], first_page: bool) -> list[tuple[str, int]]:
    """(text, size) rows. An empty text is a gap of that size."""
    sizes = [TITLE_SIZE, NAME_SIZE, NAME_SIZE] if first_page else [HEADING_SIZE]
    width = FLYER_SIZE[0] - 2 * MARGIN
    rows = []
    for text, size in zip(lines, sizes, strict=False):
        rows += [(line, size) for line in wrap(text, size, width)]
    rows.append(("", GAP))
    for text in lines[len(sizes) :]:
        rows += [(line, BODY_SIZE) for line in wrap(text, BODY_SIZE, width)]
        if len(text) > PARAGRAPH:
            rows.append(("", GAP))
    return rows


def draw(lines: list[str], size: tuple[int, int], first_page: bool = True) -> Image.Image:
    """Black text on a white grayscale page."""
    page = Image.new("L", size, 255)
    pen = ImageDraw.Draw(page)
    y = TOP
    for text, text_size in layout(lines, first_page):
        if text:
            pen.text((MARGIN, y), text, font=font(text_size), fill=0)
        y += int(text_size * 1.6)
    return page


def roughen(page: Image.Image, level: dict[str, float], seed: int) -> Image.Image:
    """The page as a scan. Ink and paper turn gray. The page tilts. Noise and blur come last."""
    rng = random.Random(seed)  # noqa: S311 (the noise only has to look random)
    ink, paper = int(level["ink"]), int(level["paper"])
    gray = page.point(lambda value: ink + (paper - ink) * value // 255)
    tilted = gray.rotate(
        level["tilt"], resample=Image.Resampling.BICUBIC, expand=False, fillcolor=paper
    )
    noisy = bytes(
        max(0, min(255, round(value + rng.gauss(0, level["noise"])))) for value in tilted.tobytes()
    )
    return Image.frombytes("L", tilted.size, noisy).filter(ImageFilter.GaussianBlur(level["blur"]))


def flyer_image(name: str) -> Image.Image:
    level, seed, lines = FLYERS[name]
    return roughen(draw(lines, FLYER_SIZE), LEVELS[level], seed)


def posting_images() -> list[Image.Image]:
    return [
        roughen(draw(lines, PAGE_SIZE, number == 0), LEVELS[POSTING_LEVEL], seed)
        for number, (lines, seed) in enumerate(zip(POSTING_PAGES, POSTING_SEEDS, strict=True))
    ]


def jpeg_bytes(image: Image.Image) -> bytes:
    """A plain JPEG. Pillow writes no EXIF, comment or color profile unless asked to."""
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY, dpi=(DPI, DPI))
    return buffer.getvalue()


def pdf_bytes(pages: list[Image.Image]) -> bytes:
    """An image-only PDF. Each page is a JPEG inside. Both dates are FIXED_DATE."""
    buffer = io.BytesIO()
    pages[0].save(
        buffer,
        format="PDF",
        save_all=True,
        append_images=pages[1:],
        resolution=DPI,
        creationDate=FIXED_DATE,
        modDate=FIXED_DATE,
    )
    return buffer.getvalue()


def text_of(name: str) -> str:
    """Every line drawn on a sample. Spaces join them. Tests read against this."""
    if name == POSTING_NAME:
        return " ".join(line for page in POSTING_PAGES for line in page)
    return " ".join(FLYERS[name][2])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name in FLYERS:
        (OUT / name).write_bytes(jpeg_bytes(flyer_image(name)))
    (OUT / POSTING_NAME).write_bytes(pdf_bytes(posting_images()))
    for path in sorted(OUT.iterdir()):
        print(f"{path.name}  {path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()

"""Writes the four sample documents in samples/documents/.

Every company in them is made up. No person, email or phone number appears.
`uv run python scripts/make_samples.py` writes the same files every time. On one machine
the bytes are the same too.
"""

import io
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import docx
import openpyxl
from fpdf import FPDF

OUT = Path(__file__).resolve().parents[1] / "samples" / "documents"

# Every file needs some date. Zip files can't go earlier than this one. The PDFs use it too.
FIXED_DATE = datetime(1980, 1, 1, tzinfo=UTC)
AUTHOR = "DataPipeline sample"

NORDLICHT = {
    "title": "Data Engineer",
    "Company": "Nordlicht Analytics",
    "Location": "Hamburg, Germany",
    "Category": "IT",
    "Pay": "EUR 55,000 to 70,000 a year",
    "Contract": "Full time, permanent",
    "description": (
        "Nordlicht Analytics helps shipping firms plan their routes. It needs a data engineer "
        "to build and run its data pipelines. You will work with Python, SQL and cloud "
        "storage. Two years of work on data pipelines is enough."
    ),
}

KANAL = [
    {
        "title": "Backend Developer",
        "Company": "Kanal Werks",
        "Location": "Amsterdam, Netherlands",
        "Category": "IT",
        "Pay": "EUR 60,000 to 75,000 a year",
        "Contract": "Full time, permanent",
        "description": "You will build the services behind the booking app in Go and Python.",
    },
    {
        "title": "Data Analyst",
        "Company": "Kanal Werks",
        "Location": "Amsterdam, Netherlands",
        "Category": "IT",
        "Pay": "EUR 48,000 to 58,000 a year",
        "Contract": "Full time, permanent",
        "description": "You will turn ticket data into reports for its city partners.",
    },
    {
        "title": "Support Lead",
        "Company": "Kanal Werks",
        "Location": "Amsterdam, Netherlands",
        "Category": "Customer Services",
        "Pay": "EUR 45,000 to 52,000 a year",
        "Contract": "Full time, contract",
        "description": "You will lead a team of six that answers riders by chat and phone.",
    },
]

ZORZA = {
    "title": "Logistics Planner",
    "Company": "Zorza Freight",
    "Location": "Krakow, Poland",
    "Category": "Logistics",
    "Pay": "PLN 120,000 to 150,000 a year",
    "Contract": "Full time, permanent",
    "description": (
        "Zorza Freight moves goods by road between Poland and Germany. You will plan routes "
        "and loads for a fleet of 40 trucks. You speak Polish and English."
    ),
}

OPEN_ROLES_HEADER = [
    "Title",
    "Company",
    "City",
    "Country",
    "Category",
    "Currency",
    "Pay from",
    "Pay to",
    "Midpoint",
    "Contract",
]

OPEN_ROLES = [
    ["Cloud Engineer", "Thamesbrook Studio", "London", "United Kingdom", "IT", "GBP",
     60000, 75000, "Full time, permanent"],
    ["Platform Engineer", "Nordlicht Analytics", "Bremen", "Germany", "IT", "EUR",
     58000, 72000, "Full time, contract"],
    ["Product Designer", "Atelier Vellane", "Lyon", "France", "Creative", "EUR",
     42000, 52000, "Full time, permanent"],
    ["Sales Executive", "Atelier Vellane", "Paris", "France", "Sales", "EUR",
     38000, 50000, "Full time, permanent"],
    ["Frontend Developer", "Lagunare Software", "Milan", "Italy", "IT", "EUR",
     35000, 45000, "Full time, permanent"],
    ["Data Scientist", "Prairie Ledger", "Denver", "United States", "IT", "USD",
     110000, 140000, "Full time, permanent"],
    ["Accountant", "Prairie Ledger", "Chicago", "United States", "Accounting", "USD",
     70000, 85000, "Part time, permanent"],
    ["DevOps Engineer", "Donaublick Systems", "Vienna", "Austria", "IT", "EUR",
     55000, 68000, "Full time, permanent"],
    ["Warehouse Lead", "Zorza Freight", "Gdansk", "Poland", "Logistics", "PLN",
     90000, 110000, "Full time, permanent"],
    ["HR Partner", "Kanal Werks", "Utrecht", "Netherlands", "HR", "EUR",
     50000, 60000, "Part time, contract"],
]  # fmt: skip

LABELS = ("Company", "Location", "Category", "Pay", "Contract")


def posting_lines(posting: dict[str, str]) -> list[str]:
    """A posting's title and its labeled lines. The description is written after them."""
    return [posting["title"], *(f"{label}: {posting[label]}" for label in LABELS)]


def new_pdf(title: str) -> FPDF:
    pdf = FPDF(format="A4")
    # Compressed streams depend on the zlib build. Plain streams are the same everywhere.
    pdf.set_compression(False)
    pdf.set_creation_date(FIXED_DATE)
    pdf.set_author(AUTHOR)
    pdf.set_creator(AUTHOR)
    pdf.set_title(title)
    pdf.set_margins(20, 20, 20)
    pdf.add_page()
    return pdf


def write_posting(pdf: FPDF, posting: dict[str, str], width: float) -> None:
    lines = posting_lines(posting)
    pdf.set_font("Helvetica", style="B", size=14)
    pdf.multi_cell(width, 8, lines[0], new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=11)
    for line in lines[1:]:
        pdf.multi_cell(width, 6, line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.multi_cell(width, 6, posting["description"], new_x="LMARGIN", new_y="NEXT")


def one_column_pdf(path: Path) -> None:
    pdf = new_pdf("Data Engineer at Nordlicht Analytics")
    write_posting(pdf, NORDLICHT, pdf.epw)
    path.write_bytes(bytes(pdf.output()))


def two_column_pdf(path: Path) -> None:
    """The careers brochure. Jobs 1 and 2 fill the left column and job 3 the right."""
    pdf = new_pdf("Kanal Werks careers")
    gutter = 14
    width = (pdf.epw - gutter) / 2
    top = pdf.get_y()
    for column, postings in ((0, KANAL[:2]), (1, KANAL[2:])):
        left = pdf.l_margin + column * (width + gutter)
        pdf.set_left_margin(left)
        pdf.set_xy(left, top)
        if column == 0:
            pdf.set_font("Helvetica", style="B", size=16)
            pdf.multi_cell(width, 9, "Kanal Werks careers", new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", size=11)
            pdf.multi_cell(
                width,
                6,
                "Kanal Werks builds booking software for city transport in Amsterdam.",
                new_x="LMARGIN",
                new_y="NEXT",
            )
            pdf.ln(4)
        for posting in postings:
            write_posting(pdf, posting, width)
            pdf.ln(6)
    pdf.set_left_margin(20)
    path.write_bytes(bytes(pdf.output()))


def docx_posting(path: Path) -> None:
    document = docx.Document()
    lines = posting_lines(ZORZA)
    document.add_heading(lines[0], level=1)
    for line in lines[1:]:
        document.add_paragraph(line)
    document.add_paragraph(ZORZA["description"])
    buffer = io.BytesIO()
    document.save(buffer)
    path.write_bytes(fixed_zip(buffer.getvalue()))


def xlsx_open_roles(path: Path) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Open roles"
    sheet.append(OPEN_ROLES_HEADER)
    for number, row in enumerate(OPEN_ROLES, start=2):
        *front, contract = row
        sheet.append([*front, f"=AVERAGE(G{number}:H{number})", contract])
    buffer = io.BytesIO()
    book.save(buffer)
    path.write_bytes(fixed_zip(buffer.getvalue()))


def _clean_core(xml: bytes) -> bytes:
    """Drops created and modified dates. The creator becomes the sample's author."""
    text = xml.decode("utf-8")
    text = re.sub(r"<dcterms:(created|modified)[^>]*>[^<]*</dcterms:\1>", "", text)
    for tag in ("dc:creator", "cp:lastModifiedBy"):
        text = re.sub(rf"<{tag}([^>]*)>[^<]*</{tag}>", rf"<{tag}\1>{AUTHOR}</{tag}>", text)
    return text.encode("utf-8")


# python-docx's template carries a blank thumbnail image. The samples hold no image at all.
THUMBNAIL = "docProps/thumbnail.jpeg"


def _without_thumbnail(name: str, body: bytes) -> bytes:
    """Drops the thumbnail's relationship and its content type from the package's lists."""
    text = body.decode("utf-8")
    if name == "_rels/.rels":
        text = re.sub(rf'<Relationship [^>]*Target="{THUMBNAIL}"[^>]*/>', "", text)
    elif name == "[Content_Types].xml":
        text = re.sub(r'<Default [^>]*Extension="jpeg"[^>]*/>', "", text)
    return text.encode("utf-8")


def fixed_zip(data: bytes) -> bytes:
    """The same zip with every entry dated FIXED_DATE and no dates in its properties.

    The template's thumbnail is left out.
    """
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            if info.filename == THUMBNAIL:
                continue
            body = source.read(info.filename)
            if info.filename == "docProps/core.xml":
                body = _clean_core(body)
            if info.filename in ("_rels/.rels", "[Content_Types].xml"):
                body = _without_thumbnail(info.filename, body)
            entry = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            # Python fills in the system that wrote the zip. Pinning it gives the same bytes.
            entry.create_system = 3
            entry.external_attr = 0o644 << 16
            target.writestr(entry, body)
    return out.getvalue()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    one_column_pdf(OUT / "nordlicht-data-engineer.pdf")
    two_column_pdf(OUT / "kanal-careers-brochure.pdf")
    docx_posting(OUT / "zorza-logistics-planner.docx")
    xlsx_open_roles(OUT / "open-roles.xlsx")
    for path in sorted(OUT.iterdir()):
        print(f"{path.name}  {path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()

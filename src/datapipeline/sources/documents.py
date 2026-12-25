"""Job postings in PDF, DOCX and Excel files.

A posting in a PDF or DOCX starts with a title line. Labeled lines for Company, Location,
Category, Pay and Contract follow. A short description ends it. An Excel sheet has a
header row.
"""

import io
import re
from dataclasses import dataclass, field
from typing import Any

from datapipeline.config import COUNTRY_NAMES
from datapipeline.schema import AD_FIELDS
from datapipeline.sources import pay
from datapipeline.sources.formulas import Unsupported, sheet_value

SOURCE = "document"
KINDS = {".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx"}
LABELS = ("Company", "Location", "Category", "Pay", "Contract")
SNIPPET_LENGTH = 500

# The width of the empty strip between two columns. It's a share of the page's width.
GUTTER_SHARE = 0.04

_PAY = re.compile(r"([A-Z]{3}) (\d.*?) to (\d.*)")
_LABELED = re.compile(rf"^({'|'.join(LABELS)}):\s*(.*)$")


@dataclass
class Document:
    """What one file gave. It holds the text, the postings and the formulas left unworked."""

    text: str
    postings: list[dict[str, str]]
    formulas_failed: int = 0
    rows: list[list[Any]] = field(default_factory=list)


def postings_from_lines(lines: list[str]) -> list[dict[str, str]]:
    """Finds postings in lines of text. A posting starts at a line followed by a Company line."""
    clean = [line.strip() for line in lines if line.strip()]
    postings: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    description: list[str] = []
    for index, line in enumerate(clean):
        following = clean[index + 1] if index + 1 < len(clean) else ""
        if following.startswith("Company:") and not _LABELED.match(line):
            if current is not None:
                current["description"] = " ".join(description)
                postings.append(current)
            current, description = {"title": line}, []
            continue
        if current is None:
            continue
        labeled = _LABELED.match(line)
        if labeled and labeled.group(1) not in current:
            current[labeled.group(1)] = labeled.group(2).strip()
        else:
            description.append(line)
    if current is not None:
        current["description"] = " ".join(description)
        postings.append(current)
    return postings


def _page_lines(page: Any) -> list[str]:
    """A page's lines. A page with an empty middle strip is read one column at a time."""
    middle, half_strip = page.width / 2, page.width * GUTTER_SHARE / 2
    words = page.extract_words()
    crosses = any(w["x0"] < middle + half_strip and w["x1"] > middle - half_strip for w in words)
    left_words = [w for w in words if w["x1"] <= middle]
    right_words = [w for w in words if w["x0"] >= middle]
    if not crosses and left_words and right_words:
        halves = (
            page.crop((0, 0, middle, page.height)),
            page.crop((middle, 0, page.width, page.height)),
        )
        return [line for half in halves for line in (half.extract_text() or "").splitlines()]
    return (page.extract_text() or "").splitlines()


def read_pdf(body: bytes) -> Document:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(body)) as pdf:
        lines = [line for page in pdf.pages for line in _page_lines(page)]
    return Document(text="\n".join(lines), postings=postings_from_lines(lines))


def read_docx(body: bytes) -> Document:
    import docx

    lines = [paragraph.text for paragraph in docx.Document(io.BytesIO(body)).paragraphs]
    return Document(text="\n".join(lines), postings=postings_from_lines(lines))


def read_xlsx(body: bytes) -> Document:
    """The first sheet's rows. A formula with no saved value is worked out.

    One the evaluator can't work out stays empty and is counted.
    """
    import openpyxl

    saved = openpyxl.load_workbook(io.BytesIO(body), data_only=True).worksheets[0]
    formulas = openpyxl.load_workbook(io.BytesIO(body)).worksheets[0]
    header = [str(cell.value).strip() for cell in saved[1]]
    failed = 0
    rows: list[list[Any]] = []
    for saved_row, formula_row in zip(
        saved.iter_rows(min_row=2), formulas.iter_rows(min_row=2), strict=True
    ):
        values = []
        for saved_cell, formula_cell in zip(saved_row, formula_row, strict=True):
            value = saved_cell.value
            formula = formula_cell.value
            if value is None and isinstance(formula, str) and formula.startswith("="):
                try:
                    value = sheet_value(formulas, formula_cell.coordinate)
                except Unsupported:
                    failed += 1
            values.append(value)
        if any(value is not None for value in values):
            rows.append(values)
    lines = ["\t".join(header)] + ["\t".join(_cell_text(v) for v in row) for row in rows]
    postings = [_posting_from_row(dict(zip(header, row, strict=True))) for row in rows]
    return Document(text="\n".join(lines), postings=postings, formulas_failed=failed, rows=rows)


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _posting_from_row(row: dict[str, Any]) -> dict[str, str]:
    pay = ""
    if row.get("Currency") and row.get("Pay from") is not None and row.get("Pay to") is not None:
        pay = f"{row['Currency']} {_cell_text(row['Pay from'])} to {_cell_text(row['Pay to'])}"
    place = ", ".join(str(row[key]) for key in ("City", "Country") if row.get(key))
    return {
        "title": str(row.get("Title") or ""),
        "Company": str(row.get("Company") or ""),
        "Location": place,
        "Category": str(row.get("Category") or ""),
        "Pay": pay,
        "Contract": str(row.get("Contract") or ""),
        "description": "",
    }


READERS = {"pdf": read_pdf, "docx": read_docx, "xlsx": read_xlsx}


def read(kind: str, body: bytes) -> Document:
    return READERS[kind](body)


def _pay(text: str) -> tuple[str | None, float | None, float | None]:
    match = _PAY.match(text or "")
    if not match:
        return None, None, None
    currency, low, high = match.groups()
    return currency, pay.amounts(low)[0], pay.amounts(high)[0]


def _contract(text: str) -> tuple[str | None, str | None]:
    words = (text or "").lower()
    time = "full_time" if "full time" in words else "part_time" if "part time" in words else None
    kind = "permanent" if "permanent" in words else "contract" if "contract" in words else None
    return time, kind


def ad_from_posting(posting: dict[str, str], file_name: str, number: int) -> dict[str, Any]:
    """Builds the ad's fields from one posting. A file has no URL and no date."""
    location = posting.get("Location") or None
    country_name = location.rsplit(",", 1)[-1].strip().lower() if location else ""
    currency, salary_min, salary_max = _pay(posting.get("Pay", ""))
    contract_time, contract_type = _contract(posting.get("Contract", ""))
    ad = {
        "source": SOURCE,
        "source_id": f"{file_name}:{number}",
        "country": COUNTRY_NAMES.get(country_name),
        "category": posting.get("Category") or None,
        "title": posting.get("title") or None,
        "company": posting.get("Company") or None,
        "location": location,
        "snippet": (posting.get("description") or "")[:SNIPPET_LENGTH] or None,
        "salary_min": salary_min,
        "salary_max": salary_max,
        "currency": currency,
        "salary_is_estimate": False if salary_min is not None else None,
        "salary_period": pay.period(posting.get("Pay", "")) if salary_min is not None else None,
        "contract_time": contract_time,
        "contract_type": contract_type,
    }
    return {name: ad.get(name) for name in AD_FIELDS}

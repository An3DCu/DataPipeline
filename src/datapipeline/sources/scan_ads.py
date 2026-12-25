"""One ad from a scanned posting's text.

The first three lines are the title, the company and the place. A description follows. Then
come a pay line and a contract line.
"""

import re
from typing import Any

from datapipeline.config import COUNTRY_NAMES
from datapipeline.schema import AD_FIELDS
from datapipeline.sources import pay
from datapipeline.sources.documents import SNIPPET_LENGTH
from datapipeline.sources.ocr import SOURCE

# English, German, Dutch, French, Polish and Italian. Tesseract can read a colon as a semicolon.
PAY_LINE = re.compile(
    r"(?:Salary|Gehalt|Salaris|Salaire|Wynagrodzenie|Stipendio)\s*[:;]\s*(.+)", re.I
)
CONTRACT_LINE = re.compile(r"(?:Contract|Vertrag|Contrat|Umowa|Contratto)\s*[:;]\s*(.+)", re.I)
CURRENCY = re.compile(r"\b(EUR|GBP|USD|PLN)\b")

CONTRACT_TIMES = {
    "full_time": (
        "full time",
        "Vollzeit",
        "voltijd",
        "temps plein",
        "pełny etat",
        "tempo pieno",
    ),
    "part_time": (
        "part time",
        "Teilzeit",
        "deeltijd",
        "temps partiel",
        "część etatu",
        "tempo parziale",
    ),
}
CONTRACT_TYPES = {
    "permanent": (
        "permanent",
        "unbefristet",
        "vast",
        "CDI",
        "czas nieokreślony",
        "tempo indeterminato",
    ),
    "contract": (
        "contract",
        "befristet",
        "tijdelijk",
        "CDD",
        "czas określony",
        "tempo determinato",
    ),
}


def _named(text: str, table: dict[str, tuple[str, ...]]) -> str | None:
    return next((name for name, words in table.items() if pay.has_words(text, words)), None)


def _pay_fields(text: str) -> dict[str, Any]:
    """The pay a line states. A line with no currency or amount gives nothing."""
    currency, stated = CURRENCY.search(text), pay.amounts(text)
    if currency is None or not stated:
        return {}
    return {
        "salary_min": stated[0],
        "salary_max": stated[1] if len(stated) > 1 else None,
        "currency": currency.group(1),
        "salary_is_estimate": False,
        "salary_period": pay.period(text),
    }


def ad_from_text(text: str, file_name: str) -> dict[str, Any] | None:
    """Builds the ad's fields. None when the text isn't laid out like a posting."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 4 or "," not in lines[2]:
        return None
    title, company, place = lines[:3]
    body = lines[3:]
    pay_line = next((m for line in body if (m := PAY_LINE.fullmatch(line))), None)
    contract_line = next((m for line in body if (m := CONTRACT_LINE.fullmatch(line))), None)
    if pay_line is None and contract_line is None:
        return None
    labeled = [
        i for i, line in enumerate(body) if PAY_LINE.match(line) or CONTRACT_LINE.match(line)
    ]
    contract = contract_line.group(1) if contract_line else ""
    ad = {
        "source": SOURCE,
        "source_id": file_name,
        "country": COUNTRY_NAMES.get(place.rsplit(",", 1)[-1].strip().lower()),
        "title": title,
        "company": company,
        "location": place,
        "snippet": " ".join(body[: labeled[0]])[:SNIPPET_LENGTH] or None,
        "contract_time": _named(contract, CONTRACT_TIMES),
        "contract_type": _named(contract, CONTRACT_TYPES),
        **(_pay_fields(pay_line.group(1)) if pay_line else {}),
    }
    return {field: ad.get(field) for field in AD_FIELDS}

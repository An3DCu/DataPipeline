"""The cleaning rules. Each one has a name. Each value it changes becomes a step.

The raw ad is never changed. The clean ad is a new record.
"""

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from datapipeline.clean.tables import (
    CATEGORY_TABLE,
    ITALIAN_NAMES,
    NOT_REMOTE,
    OTHER_CATEGORY,
    REMOTE_WORDS,
    SHORT_NAMES,
    YEARLY_PAY,
)
from datapipeline.config import CATEGORIES
from datapipeline.schema import AD_FIELDS
from datapipeline.sources import workingnomads

# The fields a clean ad names in its own way. Every other field keeps its raw name.
CLEAN_NAMES = {
    "location": "place",
    "salary_min": "pay_min",
    "salary_max": "pay_max",
    "salary_is_estimate": "pay_is_estimate",
    "salary_period": "pay_period",
}
TEXT_FIELDS = ("title", "company", "place", "snippet")

# These are the soft hyphen, the zero-width space, the word joiner and the byte order mark.
INVISIBLE = re.compile("[\u00ad\u200b\u2060\ufeff]")

# A marker such as (m/w/d) names the genders a job is open to.
_LETTER = r"(?:nb|div|[mwfhkvdxn])"
_LETTERS = rf"{_LETTER}(?:\s*[/|,]\s*{_LETTER}){{1,3}}\.?"
_WORDS = r"all genders?|alle geschlechter|gn|a\*|m w d|w m d"
MARKER = re.compile(
    rf"[(\[]\s*(?:{_LETTERS}|{_WORDS})\s*[)\]]"
    rf"|(?<![\w/|,.-]){_LETTERS}(?![\w/|-])"
    r"|(?<!\w)all genders(?!\w)",
    re.I,
)
# h/w is short for hardware. It isn't a marker.
HARDWARE = re.compile(r"[(\[]?\s*h\s*[/|,]\s*w\.?\s*[)\]]?", re.I)

# A French title puts a space before a colon. "(Kranken-)Pfleger" needs its dash. Both stay.
TIDY = (
    # Empty brackets go.
    (re.compile(r"\(\s*\)|\[\s*\]"), " "),
    # A mark or a space right after an opening bracket goes.
    (re.compile(r"([(\[])(?:\s*[-–—|/,;:]\s+|\s+)+"), r"\1"),
    # A mark or a space right before a closing bracket goes.
    (re.compile(r"(?:\s+[-–—|/,;:]|[|/,;:]|\s)+([)\]])"), r"\1"),
    # A space before a comma or a period goes.
    (re.compile(r"\s+([,.])(?=\s|$)"), r"\1"),
    # Only the first of several marks in a row stays.
    (re.compile(r"(\s[-–—|/])(?:\s+[-–—|/,])+(?=\s|$)"), r"\1"),
    # Marks at the start and the end go.
    (re.compile(r"^(?:[-–—|/,;:]\s*)+|(?:\s+[-–—&]|\s*[|/,;:(\[])+$"), ""),
)

WORD = re.compile(r"[^\W_]+(?:[.&][^\W_]+)*\.?")
DOTTED = re.compile(r"(?:[^\W\d_]\.)+[^\W\d_]")
# E and DE count only behind another class. Alone they're words in Italian and French.
LICENSE = re.compile(
    r"\b(?:PATENTE|PERMIS)\s+((?:AM|BE|CE|[ABCD])(?:\s*[/+,]\s*(?:AM|BE|CE|DE|[ABCDE]))*)(?!\w)"
)
REMOTE = re.compile(rf"(?:\b({'|'.join(NOT_REMOTE)})[\s-]+)?\b(?:{'|'.join(REMOTE_WORDS)})\b", re.I)


@dataclass(frozen=True)
class Step:
    """One value a rule changed. `from_id` names the copy a merged ad took the value from."""

    rule: str
    field: str
    before: Any
    after: Any
    from_id: str | None = None


@dataclass(frozen=True)
class Cleaned:
    ad: dict[str, Any]
    steps: tuple[Step, ...]


def _spaces(text: str) -> str:
    return " ".join(text.split())


def clean_text(text: str) -> str:
    """Turns HTML codes into characters. Drops invisible characters and extra spaces."""
    return _spaces(INVISIBLE.sub("", html.unescape(text)))


def without_marker(title: str) -> str:
    return _spaces(MARKER.sub(lambda m: m[0] if HARDWARE.fullmatch(m[0]) else " ", title))


def tidy(title: str) -> str:
    """Drops stray marks and empty brackets. One fix can uncover the next."""
    before = None
    while title != before:
        before = title
        for pattern, new in TIDY:
            title = _spaces(pattern.sub(new, title))
    return title


def _keeps_capitals(word: str, country: str | None) -> bool:
    word = word.rstrip(".")
    return (
        word in SHORT_NAMES
        or (country == "it" and word in ITALIAN_NAMES)
        or any(char.isdigit() for char in word)
        or "&" in word
        or DOTTED.fullmatch(word) is not None
    )


def sentence_case(title: str, country: str | None) -> str:
    """Rewrites a title in all capitals. Any other title stays as it is."""
    if not title.isupper():
        return title
    classes = [match.span(1) for match in LICENSE.finditer(title)]

    def lower(match: re.Match[str]) -> str:
        is_class = any(start <= match.start() < end for start, end in classes)
        return match[0] if is_class or _keeps_capitals(match[0], country) else match[0].lower()

    title = WORD.sub(lower, title)
    first = next(i for i, char in enumerate(title) if char.isalpha())
    return title[:first] + title[first].upper() + title[first + 1 :]


def category(name: str | None) -> str:
    """One of Adzuna's categories for any source's name."""
    return name if name in CATEGORIES else CATEGORY_TABLE.get(name, OTHER_CATEGORY)


def is_yearly(low: float | None, high: float | None, currency: str | None) -> bool:
    """True when every stated value lies inside the currency's yearly range."""
    stated = [value for value in (low, high) if value is not None]
    if not stated or currency not in YEARLY_PAY:
        return False
    lowest, highest = YEARLY_PAY[currency]
    return all(lowest <= value <= highest for value in stated)


def says_remote(title: str) -> bool:
    return any(match[1] is None for match in REMOTE.finditer(title))


def clean_ad(raw: Mapping[str, Any]) -> Cleaned:
    """Runs every rule over one raw ad. The rules run in a fixed order."""
    ad = {CLEAN_NAMES.get(field, field): raw.get(field) for field in AD_FIELDS}
    ad["is_remote"] = None
    steps = []

    def change(rule: str, field: str, after: Any) -> None:
        if after != ad[field]:
            steps.append(Step(rule, field, ad[field], after))
            ad[field] = after

    def change_title(rule: str, new: str) -> None:
        change(rule, "title", new or None)

    for field in TEXT_FIELDS:
        if ad[field] is not None:
            change("text_cleanup", field, clean_text(ad[field]) or None)
    change_title("title_gender_marker", without_marker(ad["title"] or ""))
    change_title("title_tidy", tidy(ad["title"] or ""))
    change_title("title_capitals", sentence_case(ad["title"] or "", ad["country"]))
    change("category_table", "category", category(ad["category"]))
    if ad["pay_min"] == 0:
        change("pay_zero", "pay_min", None)
    if ad["pay_period"] is None and is_yearly(ad["pay_min"], ad["pay_max"], ad["currency"]):
        change("pay_year_range", "pay_period", "year")
    if ad["source"] == workingnomads.SOURCE:
        change("remote_job_board", "is_remote", True)
    elif says_remote(ad["title"] or ""):
        change("remote_title", "is_remote", True)
    return Cleaned(ad, tuple(steps))

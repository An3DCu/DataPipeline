"""Pay periods and amounts as job postings in six languages write them."""

import re

# Each row holds the words in English, German, Dutch, French, Polish and Italian.
PERIOD_WORDS = {
    "year": ("a year", "im Jahr", "pro Jahr", "per jaar", "par an", "rocznie", "all'anno"),
    "month": (
        "a month",
        "im Monat",
        "pro Monat",
        "per maand",
        "par mois",
        "miesięcznie",
        "al mese",
    ),
    "hour": ("an hour", "pro Stunde", "per uur", "par heure", "za godzinę", "all'ora"),
}

# Groups of three digits are thousands. One or two digits after a dot or comma are decimals.
_AMOUNT = re.compile(
    r"\d{1,3}(?:[ .,\u00a0\u202f]\d{3})+(?!\d)(?:[.,]\d{1,2}(?!\d))?|\d+(?:[.,]\d{1,2}(?!\d))?"
)


def has_words(text: str, words: tuple[str, ...]) -> bool:
    """True when one of the words stands in the text as a whole word."""
    return any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.I) for word in words)


def period(text: str) -> str | None:
    """The one pay period a text names. None when it names none or several."""
    named = [name for name, words in PERIOD_WORDS.items() if has_words(text, words)]
    return named[0] if len(named) == 1 else None


def amounts(text: str) -> list[float]:
    """Every amount in a text."""
    return [_number(match.group()) for match in _AMOUNT.finditer(text)]


def _number(written: str) -> float:
    decimals = re.search(r"[.,](\d{1,2})$", written)
    whole = written[: decimals.start()] if decimals else written
    return float(re.sub(r"\D", "", whole) + (f".{decimals.group(1)}" if decimals else ""))

"""The monthly call budget. A month is a calendar month in UTC."""

from datetime import UTC, datetime


def month_start(at: datetime) -> datetime:
    """The first moment of the UTC month that holds `at`."""
    if at.tzinfo is None:
        raise ValueError("A time without a time zone can't be placed in a month.")
    utc = at.astimezone(UTC)
    return datetime(utc.year, utc.month, 1, tzinfo=UTC)


def next_month_start(at: datetime) -> datetime:
    """The first moment of the UTC month after the one that holds `at`."""
    start = month_start(at)
    if start.month == 12:
        return datetime(start.year + 1, 1, 1, tzinfo=UTC)
    return datetime(start.year, start.month + 1, 1, tzinfo=UTC)


def calls_left(used: int, limit: int) -> int:
    """The calls the month still allows. It never goes below 0."""
    return max(limit - used, 0)


def fits(needed: int, used: int, limit: int) -> bool:
    """Whether `needed` more calls stay inside the limit."""
    return needed <= calls_left(used, limit)

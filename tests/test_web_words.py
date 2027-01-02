"""The words of the pages. Every expected text is written by hand."""

import pytest

from datapipeline.config import CATEGORIES, COUNTRIES
from datapipeline.schema import TRACKED_FIELDS
from datapipeline.web import words
from datapipeline.web.ads import changes
from test_web_app import clean_ad


def test_every_country_category_and_field_has_a_name():
    assert tuple(words.COUNTRIES) == COUNTRIES
    assert tuple(words.CATEGORIES) == CATEGORIES
    shown = changes(dict.fromkeys(TRACKED_FIELDS))
    assert set(shown) <= set(words.FIELDS)


@pytest.mark.parametrize(
    ("low", "high", "currency", "period", "expected"),
    [
        (42000.0, 48000.0, "EUR", "year", "42,000 to 48,000 EUR a year"),
        (42000.0, 42000.0, "EUR", "year", "42,000 EUR a year"),
        (42000.4, 48000.6, "PLN", "month", "42,000 to 48,001 PLN a month"),
        (14.5, 16.0, "GBP", "hour", "14.50 to 16 GBP an hour"),
        (14.5, 16.0, "GBP", None, "14.50 to 16 GBP"),
        (None, 48000.0, "USD", "year", "Up to 48,000 USD a year"),
        (42000.0, None, "USD", "year", "From 42,000 USD a year"),
        (None, None, "USD", None, "No pay stated"),
    ],
)
def test_pay_as_words(low, high, currency, period, expected):
    pay = {"pay_min": low, "pay_max": high, "currency": currency, "pay_period": period}
    assert words.pay(pay) == expected


@pytest.mark.parametrize(
    ("place", "country", "expected"),
    [
        ("Hamburg", "de", "Nordlicht Klinik, Hamburg, Germany"),
        ("Hamburg, Deutschland", "de", "Nordlicht Klinik, Hamburg, Deutschland"),
        ("Milan, Italy", "it", "Nordlicht Klinik, Milan, Italy"),
        # The place names another country than the ad's own field.
        ("Milan, Italy", "fr", "Nordlicht Klinik, Milan, Italy, France"),
        (None, "us", "Nordlicht Klinik, the US"),
        ("Europe", None, "Nordlicht Klinik, Europe"),
        (None, None, "Nordlicht Klinik"),
    ],
)
def test_where_a_job_is(place, country, expected):
    assert words.where(clean_ad(1, "Koch", place=place, country=country)) == expected


def test_lists_and_small_numbers():
    found = [words.listed(names) for names in ([], ["a"], ["a", "b"], ["a", "b", "c"])]
    assert found == ["", "a", "a and b", "a, b and c"]
    assert [words.counted(n) for n in (1, 10, 11, 1200)] == ["One", "Ten", "11", "1,200"]


def test_a_day_has_no_zero_in_front():
    assert words.day("2026-12-03T23:59:59Z") == "3 December 2026"
    assert words.day("2026-12-26") == "26 December 2026"

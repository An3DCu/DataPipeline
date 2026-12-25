"""Pay periods and amounts. Every line is made up."""

import pytest

from datapipeline.sources.pay import amounts, has_words, period


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("GBP 30,000 to 34,000 a year", "year"),
        ("EUR 1.400 bis 1.700 im Monat", "month"),
        ("EUR 3.800 tot 4.600 per maand", "month"),
        ("36 000 à 42 000 EUR par an", "year"),
        ("od 7 000 do 8 500 PLN miesięcznie", "month"),
        ("da 34.000 a 40.000 EUR all'anno", "year"),
        ("EUR 12,50 pro Stunde", "hour"),
        ("30 PLN za godzinę", "hour"),
        ("EUR 30,000", None),
        ("a month or a year", None),
        ("par anniversaire", None),
    ],
)
def test_a_text_names_one_period_or_none(text, named):
    assert period(text) == named


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("GBP 30,000 to 34,000 a year", [30000.0, 34000.0]),
        ("EUR 1.400 bis 1.700 im Monat", [1400.0, 1700.0]),
        ("36 000 à 42 000 EUR par an", [36000.0, 42000.0]),
        ("EUR 12,50 pro Stunde", [12.5]),
        ("EUR 12.5 to 14.75 an hour", [12.5, 14.75]),
        ("PLN 1 250 000,99", [1250000.99]),
        ("USD 1,234.50", [1234.5]),
        ("EUR 950", [950.0]),
        ("EUR 34.000. a 40.000", [34000.0, 40000.0]),
        ("no pay named", []),
    ],
)
def test_three_digits_make_thousands_and_one_or_two_make_decimals(text, values):
    assert amounts(text) == values


def test_a_word_inside_another_word_does_not_count():
    assert not has_words("unbefristet", ("befristet",))
    assert has_words("Teilzeit, befristet", ("befristet",))

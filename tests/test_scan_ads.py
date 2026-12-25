"""Ads from the text of scanned postings. Every company in them is made up."""

import pytest

from datapipeline.schema import AD_FIELDS
from datapipeline.sources.scan_ads import ad_from_text

GERMAN = """Werkstudent Datenanalyse (m/w/d)
Nordlicht Analytics
Hamburg, Deutschland
Nordlicht Analytics sucht Verstärkung für die Datenanalyse. Du
baust Berichte mit Python und SQL.

Gehalt: EUR 1.400 bis 1.700 im Monat
Vertrag: Teilzeit, befristet"""


def test_every_field_comes_from_its_line():
    ad = ad_from_text(GERMAN, "flyer-2-deu.jpg")
    given = {field: value for field, value in ad.items() if value is not None}
    assert given == {
        "source": "scan",
        "source_id": "flyer-2-deu.jpg",
        "country": "de",
        "title": "Werkstudent Datenanalyse (m/w/d)",
        "company": "Nordlicht Analytics",
        "location": "Hamburg, Deutschland",
        "snippet": "Nordlicht Analytics sucht Verstärkung für die Datenanalyse. Du "
        "baust Berichte mit Python und SQL.",
        "salary_min": 1400.0,
        "salary_max": 1700.0,
        "currency": "EUR",
        "salary_is_estimate": False,
        "salary_period": "month",
        "contract_time": "part_time",
        "contract_type": "contract",
    }
    assert list(ad) == list(AD_FIELDS)


@pytest.mark.parametrize(
    ("place", "pay", "contract", "expected"),
    [
        (
            "London, United Kingdom",
            "Salary: GBP 30,000 to 34,000 a year",
            "Contract: full time, permanent",
            ("gb", 30000.0, 34000.0, "GBP", "year", "full_time", "permanent"),
        ),
        (
            "Amsterdam, Nederland",
            "Salaris: EUR 3.800 tot 4.600 per maand",
            "Contract: voltijd, vast",
            ("nl", 3800.0, 4600.0, "EUR", "month", "full_time", "permanent"),
        ),
        (
            "Lyon, France",
            "Salaire : 36 000 à 42 000 EUR par an",
            "Contrat : CDI, temps plein",
            ("fr", 36000.0, 42000.0, "EUR", "year", "full_time", "permanent"),
        ),
        (
            "Gdańsk, Polska",
            "Wynagrodzenie: od 7 000 do 8 500 PLN miesięcznie",
            "Umowa: pełny etat, na czas nieokreślony",
            ("pl", 7000.0, 8500.0, "PLN", "month", "full_time", "permanent"),
        ),
        (
            "Venezia, Italia",
            "Stipendio: da 34.000 a 40.000 EUR all'anno",
            "Contratto; tempo pieno, a tempo indeterminato",
            ("it", 34000.0, 40000.0, "EUR", "year", "full_time", "permanent"),
        ),
        (
            "Wien, Österreich",
            "Gehalt: 14,50 EUR pro Stunde",
            "Vertrag: Teilzeit, unbefristet",
            ("at", 14.5, None, "EUR", "hour", "part_time", "permanent"),
        ),
    ],
)
def test_the_lines_read_in_each_language(place, pay, contract, expected):
    ad = ad_from_text(f"Title\nCompany\n{place}\nA few words.\n{pay}\n{contract}", "a.png")
    names = ("country", "salary_min", "salary_max", "currency", "salary_period")
    names += ("contract_time", "contract_type")
    assert tuple(ad[name] for name in names) == expected
    assert ad["snippet"] == "A few words."


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Title\nCompany\nLondon, United Kingdom",
        "Title\nCompany\nLondon\nSalary: GBP 30,000 a year",
        "Title\nCompany\nLondon, United Kingdom\nOnly a description here.",
    ],
)
def test_a_text_laid_out_another_way_gives_no_ad(text):
    assert ad_from_text(text, "a.png") is None


def test_pay_without_a_currency_is_left_out():
    text = "Title\nCompany\nLondon, United Kingdom\nSalary: 30,000 a year\nContract: permanent"
    ad = ad_from_text(text, "a.png")
    assert (ad["salary_min"], ad["salary_period"], ad["contract_type"]) == (None, None, "permanent")

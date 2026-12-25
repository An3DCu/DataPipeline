"""Reading postings from the sample documents. Every expected value is typed by hand."""

import io
from pathlib import Path

import openpyxl
import pytest

from datapipeline.schema import AD_FIELDS
from datapipeline.sources.documents import ad_from_posting, postings_from_lines, read

SAMPLES = Path(__file__).parents[1] / "samples" / "documents"


def sample(name):
    return (SAMPLES / name).read_bytes()


def test_postings_start_at_a_line_followed_by_company():
    lines = [
        "Acme careers",
        "Some words before any posting.",
        "Tester",
        "Company: Acme",
        "Location: Rome, Italy",
        "Pay: EUR 30,000 to 40,000 a year",
        "First line of the text.",
        "Second line.",
        "Writer",
        "Company: Acme",
        "Contract: Part time, contract",
    ]
    assert postings_from_lines(lines) == [
        {
            "title": "Tester",
            "Company": "Acme",
            "Location": "Rome, Italy",
            "Pay": "EUR 30,000 to 40,000 a year",
            "description": "First line of the text. Second line.",
        },
        {
            "title": "Writer",
            "Company": "Acme",
            "Contract": "Part time, contract",
            "description": "",
        },
    ]


def test_the_one_column_pdf_gives_its_posting():
    document = read("pdf", sample("nordlicht-data-engineer.pdf"))
    assert len(document.postings) == 1
    posting = document.postings[0]
    assert posting["title"] == "Data Engineer"
    assert posting["Company"] == "Nordlicht Analytics"
    assert posting["Location"] == "Hamburg, Germany"
    assert posting["Pay"] == "EUR 55,000 to 70,000 a year"
    assert posting["description"].startswith("Nordlicht Analytics helps shipping firms")
    assert posting["description"].endswith("Two years of work on data pipelines is enough.")


def test_the_two_column_pdf_is_read_one_column_at_a_time():
    document = read("pdf", sample("kanal-careers-brochure.pdf"))
    titles = [posting["title"] for posting in document.postings]
    assert titles == ["Backend Developer", "Data Analyst", "Support Lead"]
    support = document.postings[2]
    assert support["Category"] == "Customer Services"
    assert support["Contract"] == "Full time, contract"
    assert support["description"] == (
        "You will lead a team of six that answers riders by chat and phone."
    )


def test_the_docx_gives_its_posting():
    document = read("docx", sample("zorza-logistics-planner.docx"))
    assert [posting["title"] for posting in document.postings] == ["Logistics Planner"]
    assert document.postings[0]["Pay"] == "PLN 120,000 to 150,000 a year"
    assert document.postings[0]["Location"] == "Krakow, Poland"


def test_every_midpoint_in_the_sheet_has_a_value():
    document = read("xlsx", sample("open-roles.xlsx"))
    midpoints = [row[8] for row in document.rows]
    # (from + to) / 2 for each of the 10 rows. Each was worked out by hand.
    assert midpoints == [
        67500,
        65000,
        47000,
        44000,
        40000,
        125000,
        77500,
        61500,
        100000,
        55000,
    ]
    assert document.formulas_failed == 0
    assert len(document.postings) == 10
    assert document.postings[5]["Pay"] == "USD 110000 to 140000"
    assert document.postings[5]["Location"] == "Denver, United States"


def test_a_formula_the_evaluator_does_not_know_is_counted_and_left_empty():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Title", "Company", "Pay from", "Pay to", "Midpoint"])
    sheet.append(["Tester", "Acme", 10, 20, "=VLOOKUP(C2, C2:D2, 2)"])
    buffer = io.BytesIO()
    book.save(buffer)
    document = read("xlsx", buffer.getvalue())
    assert document.formulas_failed == 1
    assert document.rows[0][4] is None


def test_a_posting_fills_the_ads_fields():
    posting = {
        "title": "Logistics Planner",
        "Company": "Zorza Freight",
        "Location": "Krakow, Poland",
        "Category": "Logistics",
        "Pay": "PLN 120,000 to 150,000 a year",
        "Contract": "Full time, permanent",
        "description": "Zorza Freight moves goods by road.",
    }
    ad = ad_from_posting(posting, "zorza-logistics-planner.docx", 1)
    assert ad == {
        "source": "document",
        "source_id": "zorza-logistics-planner.docx:1",
        "country": "pl",
        "category": "Logistics",
        "title": "Logistics Planner",
        "company": "Zorza Freight",
        "location": "Krakow, Poland",
        "area": None,
        "lat": None,
        "lon": None,
        "snippet": "Zorza Freight moves goods by road.",
        "salary_min": 120000.0,
        "salary_max": 150000.0,
        "currency": "PLN",
        "salary_is_estimate": False,
        "salary_period": "year",
        "contract_time": "full_time",
        "contract_type": "permanent",
        "posted_at": None,
        "url": None,
    }
    assert list(ad) == list(AD_FIELDS)


@pytest.mark.parametrize(
    ("contract", "expected"),
    [
        ("Part time, contract", ("part_time", "contract")),
        ("Full time", ("full_time", None)),
        ("", (None, None)),
    ],
)
def test_contract_words_map_where_they_match(contract, expected):
    ad = ad_from_posting({"title": "T", "Contract": contract}, "f.pdf", 1)
    assert (ad["contract_time"], ad["contract_type"]) == expected


def test_a_place_outside_the_8_gets_no_code_and_no_pay_means_no_estimate_flag():
    ad = ad_from_posting({"title": "T", "Location": "Brussels, Belgium"}, "f.pdf", 2)
    assert (ad["country"], ad["location"]) == (None, "Brussels, Belgium")
    assert (ad["salary_min"], ad["currency"], ad["salary_is_estimate"]) == (None, None, None)


@pytest.mark.parametrize(
    ("line", "period"),
    [
        ("EUR 3,000 to 3,500 a month", "month"),
        ("EUR 20 to 25 an hour", "hour"),
        ("EUR 45,000 to 52,000", None),
    ],
)
def test_the_period_is_read_beside_the_pay(line, period):
    ad = ad_from_posting({"title": "Planner", "Pay": line}, "a.docx", 1)
    assert ad["salary_period"] == period


def test_a_posting_without_pay_has_no_period():
    ad = ad_from_posting({"title": "Planner", "Pay": "good pay, twice a year"}, "a.docx", 1)
    assert (ad["salary_min"], ad["salary_period"]) == (None, None)


@pytest.mark.parametrize(
    ("line", "low", "high"),
    [
        ("EUR 12,50 to 14,00 an hour", 12.5, 14.0),
        ("EUR 12.50 to 14.75 an hour", 12.5, 14.75),
        ("PLN 1,250,000 to 1.300.000 a year", 1250000.0, 1300000.0),
        ("GBP 60000 to 75000", 60000.0, 75000.0),
    ],
)
def test_documents_read_numbers_like_the_scans(line, low, high):
    ad = ad_from_posting({"title": "Planner", "Pay": line}, "a.docx", 1)
    assert (ad["salary_min"], ad["salary_max"]) == (low, high)

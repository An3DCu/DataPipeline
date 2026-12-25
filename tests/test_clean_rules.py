"""Each cleaning rule on hand-built ads. The titles are made up or plain job names."""

import copy

import pytest

from datapipeline.clean.rules import (
    Step,
    category,
    clean_ad,
    clean_text,
    is_yearly,
    says_remote,
    sentence_case,
    tidy,
    without_marker,
)
from datapipeline.clean.tables import CATEGORY_TABLE, ITALIAN_NAMES, SHORT_NAMES
from datapipeline.config import CATEGORIES
from datapipeline.schema import AD_FIELDS


def raw_ad(**fields):
    ad = {
        "source": "adzuna",
        "source_id": "7",
        "country": "de",
        "category": "it-jobs",
        "title": "Koch",
        "company": "Nordlicht Kantine",
        "location": "Hamburg",
        "currency": "EUR",
    }
    return {"_id": "adzuna:7"} | {field: None for field in AD_FIELDS} | ad | fields


def steps(**fields):
    return [(s.rule, s.field, s.before, s.after) for s in clean_ad(raw_ad(**fields)).steps]


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("Food &amp; Wine", "Food & Wine"),
        ("caf&eacute;&nbsp;Nord", "café Nord"),
        ("  two   spaces\tand\na line ", "two spaces and a line"),
        ("Daten\u00adbank", "Datenbank"),
        ("Pro\u200bject", "Project"),
        ("to&NoBreak;day", "today"),
        ("\ufeffKoch", "Koch"),
        # Codes are decoded once. This text names the code itself.
        ("the &amp;amp; code", "the &amp; code"),
        # The right letter would be a guess here.
        ("caf\x82", "caf\x82"),
    ],
)
def test_text_loses_codes_spaces_and_invisible_characters(text, cleaned):
    assert clean_text(text) == cleaned


@pytest.mark.parametrize(
    "marker",
    [
        "(m/w/d)",
        "(M/W/D)",
        "[w/m/d]",
        "(m / w / d)",
        "(m|w|d)",
        "(m,w,d)",
        "(m/w/d/x)",
        "(w/m/div.)",
        "(f/m/nb)",
        "(k/m/n)",
        "(m/v/x)",
        "(m w d)",
        "(w m d)",
        "(gn)",
        "(a*)",
        "(all genders)",
        "(all gender)",
        "(alle Geschlechter)",
        "all genders",
        "H/F",
        "m/w/d",
    ],
)
def test_a_gender_marker_goes(marker):
    assert without_marker(f"Koch {marker} in Hamburg") == "Koch in Hamburg"


@pytest.mark.parametrize(
    "title",
    [
        "Techniker H/W und S/W",
        "Engineer (h/w)",
        "Köch:in",
        "Mitarbeiter/in",
        "Chargé(e) de cantine",
        "Directeur(trice)",
        "Plan d/e/f",
        "Team gn",
        "24/7 Service",
    ],
)
def test_a_title_without_a_marker_stays(title):
    assert without_marker(title) == title


@pytest.mark.parametrize(
    ("title", "tidied"),
    [
        ("Koch -", "Koch"),
        ("- Koch", "Koch"),
        ("Koch |", "Koch"),
        ("Koch (", "Koch"),
        ("Koch , Hamburg", "Koch, Hamburg"),
        ("Koch - - Hamburg", "Koch - Hamburg"),
        ("Koch (Teilzeit, )", "Koch (Teilzeit)"),
        ("Koch ( , Wien)", "Koch (Wien)"),
        ("Koch ( ) Hamburg", "Koch Hamburg"),
        ("Koch ( Hamburg )", "Koch (Hamburg)"),
        ("Koch - ( )", "Koch"),
        # The bar goes first. The empty brackets go in a second round.
        ("Koch ( | ) Hamburg", "Koch Hamburg"),
    ],
)
def test_stray_marks_go(title, tidied):
    assert tidy(title) == tidied


@pytest.mark.parametrize(
    "title",
    [
        "Cuisinier : Lyon",
        "(Kranken-)Pfleger",
        "Verkaufs-",
        "C++",
        "C#",
        ".NET Kantinenplaner",
        "Koch...",
    ],
)
def test_marks_with_a_meaning_stay(title):
    assert tidy(title) == title


@pytest.mark.parametrize(
    ("title", "country", "written"),
    [
        ("CUOCO DI BORDO", "it", "Cuoco di bordo"),
        ("KIEROWCA ŁÓDŹ", "pl", "Kierowca łódź"),
        ("CUOCO - RISTORANTE BOLOGNA", "it", "Cuoco - ristorante bologna"),
        ("OSS NOTTURNO", "it", "OSS notturno"),
        ("SVILUPPATORE SQL E PHP", "it", "Sviluppatore SQL e PHP"),
        # MI is Milan's code in Italy only.
        ("CUOCO RHO (MI)", "it", "Cuoco rho (MI)"),
        ("CUISINIER MI TEMPS", "fr", "Cuisinier mi temps"),
        ("OPERAIO R&D", "it", "Operaio R&D"),
        ("OPERAIO O.S.S. L.68", "it", "Operaio O.S.S. L.68"),
        ("2 CUOCHI", "it", "2 Cuochi"),
        ("AUTISTA PATENTE C", "it", "Autista patente C"),
        ("AUTISTA PATENTE C/E", "it", "Autista patente C/E"),
        ("CHAUFFEUR PERMIS B", "fr", "Chauffeur permis B"),
        # E and DE are words here.
        ("AUTISTA CON PATENTE E ESPERIENZA", "it", "Autista con patente e esperienza"),
        ("CHAUFFEUR AVEC PERMIS DE CONDUIRE", "fr", "Chauffeur avec permis de conduire"),
        ("AUTISTA PATENTE CARRELLO", "it", "Autista patente carrello"),
        ("SQL", "it", "SQL"),
        ("Koch FÜR HAMBURG", "de", "Koch FÜR HAMBURG"),
        ("24/7", "de", "24/7"),
        ("", "de", ""),
    ],
)
def test_a_title_in_capitals_becomes_sentence_case(title, country, written):
    assert sentence_case(title, country) == written


def test_the_name_lists_are_complete():
    assert (len(SHORT_NAMES), len(ITALIAN_NAMES), len(CATEGORY_TABLE)) == (81, 12, 20)
    assert not SHORT_NAMES & ITALIAN_NAMES
    assert set(CATEGORY_TABLE.values()) <= set(CATEGORIES)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("sales-jobs", "sales-jobs"),
        ("Development", "it-jobs"),
        ("Customer Success", "customer-services-jobs"),
        ("Management", "other-general-jobs"),
        ("Astronomy", "other-general-jobs"),
        ("unknown", "other-general-jobs"),
        (None, "other-general-jobs"),
    ],
)
def test_every_category_becomes_one_of_adzunas(name, expected):
    assert category(name) == expected


@pytest.mark.parametrize(
    ("low", "high", "currency", "yearly"),
    [
        (30000, 40000, "EUR", True),
        (10000, 500000, "GBP", True),
        (9999, 40000, "EUR", False),
        (30000, 500001, "USD", False),
        (50, 30000, "EUR", False),
        (12, 15, "GBP", False),
        (30000, None, "EUR", True),
        (None, 30000, "EUR", True),
        (None, None, "EUR", False),
        (20000, 1000000, "PLN", True),
        (19999, 60000, "PLN", False),
        (60000, 1000001, "PLN", False),
        (60000, 80000, "CAD", False),
        (60000, 80000, None, False),
    ],
)
def test_pay_is_yearly_when_both_ends_are_in_range(low, high, currency, yearly):
    assert is_yearly(low, high, currency) is yearly


def test_a_lowest_pay_of_zero_is_emptied_before_the_range_check():
    assert steps(salary_min=0.0, salary_max=30000.0) == [
        ("pay_zero", "pay_min", 0.0, None),
        ("pay_year_range", "pay_period", None, "year"),
    ]


def test_pay_outside_the_range_keeps_its_value():
    cleaned = clean_ad(raw_ad(salary_min=12.5, salary_max=14.0))
    assert cleaned.steps == ()
    assert (cleaned.ad["pay_min"], cleaned.ad["pay_max"]) == (12.5, 14.0)
    assert (cleaned.ad["pay_period"], cleaned.ad["currency"]) == (None, "EUR")


def test_a_stated_period_is_never_replaced():
    cleaned = clean_ad(raw_ad(salary_min=20000.0, salary_max=25000.0, salary_period="month"))
    assert (cleaned.ad["pay_period"], cleaned.steps) == ("month", ())


def test_an_estimate_keeps_its_flag():
    ad = clean_ad(raw_ad(salary_min=40000.0, salary_max=40000.0, salary_is_estimate=True)).ad
    assert (ad["pay_is_estimate"], ad["pay_period"]) == (True, "year")


@pytest.mark.parametrize(
    "title",
    [
        "Cook (Remote)",
        "REMOTE Cook",
        "Work From Home - Cook",
        "Cook working from home",
        "WFH Cook",
        "Koch Homeoffice",
        "Koch Home-Office möglich",
        "Koch - mobiles Arbeiten",
        "Cuisinier en télétravail",
        "Kok thuiswerken",
        "Kok vanuit huis",
        "Kucharz (praca zdalna)",
        "Kucharz zdalnie",
        "Cuoco in smart working",
        "Cuoco da remoto",
        "No smoking, remote cook",
        "Cook, not remote at first, later fully remote",
    ],
)
def test_a_title_that_offers_remote_work(title):
    assert says_remote(title)


@pytest.mark.parametrize(
    "title",
    [
        "Cook",
        "Hybrid Cook",
        "Home based Cook",
        "Remotely curious Cook",
        "Semi Remote Cook",
        "Cook (not remote)",
        "Koch (ohne Home-Office)",
        "Koch, kein Homeoffice",
    ],
)
def test_a_title_that_offers_none(title):
    assert not says_remote(title)


def test_every_working_nomads_ad_is_remote():
    assert steps(source="workingnomads", category="Sales", title="Remote Cook") == [
        ("category_table", "category", "Sales", "sales-jobs"),
        ("remote_job_board", "is_remote", None, True),
    ]
    assert clean_ad(raw_ad()).ad["is_remote"] is None


def test_every_change_is_a_step_in_order():
    raw = raw_ad(
        source="scan",
        category=None,
        title="KOCH&nbsp;(M/W/D), REMOTE -",
        company=" Nordlicht  Kantine",
        location="Hamburg,\u200b Deutschland",
        snippet="Suppe &amp; Brot",
        salary_min=30000.0,
        salary_max=36000.0,
    )
    untouched = copy.deepcopy(raw)
    cleaned = clean_ad(raw)
    assert cleaned.steps == (
        Step("text_cleanup", "title", "KOCH&nbsp;(M/W/D), REMOTE -", "KOCH (M/W/D), REMOTE -"),
        Step("text_cleanup", "company", " Nordlicht  Kantine", "Nordlicht Kantine"),
        Step("text_cleanup", "place", "Hamburg,\u200b Deutschland", "Hamburg, Deutschland"),
        Step("text_cleanup", "snippet", "Suppe &amp; Brot", "Suppe & Brot"),
        Step("title_gender_marker", "title", "KOCH (M/W/D), REMOTE -", "KOCH , REMOTE -"),
        Step("title_tidy", "title", "KOCH , REMOTE -", "KOCH, REMOTE"),
        Step("title_capitals", "title", "KOCH, REMOTE", "Koch, remote"),
        Step("category_table", "category", None, "other-general-jobs"),
        Step("pay_year_range", "pay_period", None, "year"),
        Step("remote_title", "is_remote", None, True),
    )
    assert raw == untouched


def test_an_ad_stored_without_the_newer_field_is_cleaned():
    raw = raw_ad(salary_min=30000.0, salary_max=36000.0)
    del raw["salary_period"]
    assert clean_ad(raw).ad["pay_period"] == "year"


@pytest.mark.parametrize("title", [None, "   ", "(m/w/d)"])
def test_a_title_with_no_words_ends_up_empty(title):
    assert clean_ad(raw_ad(title=title)).ad["title"] is None


def test_a_company_name_stays_whole():
    assert steps(company="NORDLICHT KANTINE GMBH") == []

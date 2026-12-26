"""Building an ad from one Adzuna result. Finding what changed between sightings."""

from datetime import UTC, datetime

import pytest

from conftest import adzuna_result
from datapipeline.schema import AD_FIELDS, ad_from_adzuna, ad_id, changed_fields


def test_every_field_comes_from_its_place(result):
    ad = ad_from_adzuna(result, "de", "it-jobs")
    assert ad == {
        "source": "adzuna",
        "source_id": "4000000001",
        "country": "de",
        "category": "it-jobs",
        "title": "Data Engineer (m/w/d)",
        "company": "Beispiel GmbH",
        "location": "Berlin, Deutschland",
        "area": ["Deutschland", "Berlin"],
        "lat": 52.52,
        "lon": 13.405,
        "snippet": "Wir suchen eine Data Engineer...",
        "salary_min": 55000.0,
        "salary_max": 70000.0,
        "currency": "EUR",
        "salary_is_estimate": True,
        "salary_period": None,
        "contract_time": "full_time",
        "contract_type": "permanent",
        "posted_at": datetime(2026, 11, 28, 9, 12, tzinfo=UTC),
        "url": "https://www.adzuna.de/details/4000000001",
    }


def test_fields_the_shape_does_not_name_stay_out(result):
    ad = ad_from_adzuna(result, "de", "it-jobs")
    assert "adref" not in ad
    assert "__CLASS__" not in ad
    assert tuple(ad) == AD_FIELDS


def test_a_missing_field_is_none():
    bare = {"id": 7, "title": "Barista"}
    ad = ad_from_adzuna(bare, "gb", "hospitality-catering-jobs")
    assert ad["source_id"] == "7"
    assert ad["company"] is None
    assert ad["salary_min"] is None
    assert ad["salary_is_estimate"] is None
    assert ad["posted_at"] is None
    assert ad["area"] is None
    assert tuple(ad) == AD_FIELDS


def test_the_requested_category_fills_in_when_the_ad_has_none():
    ad = ad_from_adzuna(adzuna_result(category=None), "de", "sales-jobs")
    assert ad["category"] == "sales-jobs"


def test_the_estimate_flag_reads_strings_and_numbers():
    assert (
        ad_from_adzuna(adzuna_result(salary_is_predicted="0"), "de", "x")["salary_is_estimate"]
        is False
    )
    assert (
        ad_from_adzuna(adzuna_result(salary_is_predicted=1), "de", "x")["salary_is_estimate"]
        is True
    )


def test_currency_follows_the_country(result):
    assert ad_from_adzuna(result, "gb", "it-jobs")["currency"] == "GBP"
    assert ad_from_adzuna(result, "pl", "it-jobs")["currency"] == "PLN"
    assert ad_from_adzuna(result, "us", "it-jobs")["currency"] == "USD"


def test_a_time_with_an_offset_becomes_utc():
    ad = ad_from_adzuna(adzuna_result(created="2026-11-28T10:12:00+01:00"), "de", "x")
    assert ad["posted_at"] == datetime(2026, 11, 28, 9, 12, tzinfo=UTC)


def test_the_id_joins_source_and_source_id():
    assert ad_id("adzuna", "4000000001") == "adzuna:4000000001"


def test_changed_fields_keep_the_old_values(result):
    old = ad_from_adzuna(result, "de", "it-jobs")
    new = ad_from_adzuna(
        adzuna_result(title="Senior Data Engineer", salary_max=80000), "de", "it-jobs"
    )
    assert changed_fields(old, new) == {"title": "Data Engineer (m/w/d)", "salary_max": 70000.0}


def test_a_new_country_is_noted_with_the_old_one(result):
    # Germany and Austria both quote pay in EUR. Only the country moves.
    old = ad_from_adzuna(result, "de", "it-jobs")
    new = ad_from_adzuna(result, "at", "it-jobs")
    assert changed_fields(old, new) == {"country": "de"}


def test_nothing_changed_gives_nothing(result):
    ad = ad_from_adzuna(result, "de", "it-jobs")
    assert changed_fields(ad, dict(ad)) == {}


LINK = "https://www.adzuna.de/land/ad/4000000001?se=FIRST&utm_medium=api&utm_source=made-up&v=AB12"


def changed_link(old, new, source="adzuna"):
    return changed_fields({"source": source, "url": old}, {"source": source, "url": new})


def test_a_link_with_only_a_new_se_is_not_noted():
    assert changed_link(LINK, LINK.replace("se=FIRST", "se=SECOND")) == {}
    assert changed_link(LINK, LINK.replace("se=FIRST&", "")) == {}


@pytest.mark.parametrize(
    "new",
    [
        LINK.replace("v=AB12", "v=CD34"),
        LINK.replace("/land/ad/", "/details/"),
        LINK.replace("adzuna.de", "adzuna.at"),
        LINK.replace("se=FIRST", "se=SECOND").replace("v=AB12", "v=CD34"),
        None,
    ],
)
def test_a_link_that_differs_elsewhere_is_noted_in_full(new):
    assert changed_link(LINK, new) == {"url": LINK}


def test_a_link_that_appears_is_noted():
    assert changed_link(None, LINK) == {"url": None}


def test_a_part_that_only_ends_in_se_counts():
    old = "https://www.adzuna.de/details/1?base=1&se=FIRST"
    assert changed_link(old, old.replace("base=1", "base=2")) == {"url": old}


def test_other_sources_links_are_compared_as_they_are():
    old = "https://www.workingnomads.com/jobs/made-up-1?se=FIRST"
    new = old.replace("FIRST", "SECOND")
    assert changed_link(old, new, "workingnomads") == {"url": old}

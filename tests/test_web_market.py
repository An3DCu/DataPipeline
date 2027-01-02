"""The market answers on hand-built ads. Every number is worked out by hand."""

import pytest

from datapipeline.config import CATEGORIES, COUNTRIES
from datapipeline.web.ads import NotReady
from datapipeline.web.market import MarketReader
from test_market import add, ranges

pytestmark = pytest.mark.stores

CREDIT = {"name": "The Adzuna API", "url": "https://www.adzuna.co.uk/"}
NOTHING = {"newest": 0, "all": 0, "paid": 0}
NOTHING |= {"lower": None, "middle": None, "upper": None, "skills": []}


def test_the_numbers_of_every_country(store, clean_ads):
    # Ten middles from 20,000 to 38,000 in steps of 2,000. Six ads name SAP and five name Java.
    ads = ranges(*range(20000, 40000, 2000))
    for number, one in enumerate(ads):
        one["skills"] = ["SAP"] * (number < 6) + ["Java"] * (number < 5) + ["Git"] * (number < 4)
    add(clean_ads, *ads, {"country": "at", "newest_run": None, "currency": "EUR"})
    add(clean_ads, {"country": None}, {"country": None})
    answer = MarketReader(store, clean_ads).countries()
    assert (answer["no_country"], answer["credit"]) == (2, CREDIT)
    assert [one["country"] for one in answer["countries"]] == list(COUNTRIES)
    found = {one["country"]: one for one in answer["countries"]}
    assert found["de"] == {
        "country": "de",
        "newest": 10,
        "all": 10,
        "paid": 10,
        "currency": "EUR",
        "lower": 24500,
        "middle": 29000,
        "upper": 33500,
        "skills": [{"skill": "SAP", "ads": 6}, {"skill": "Java", "ads": 5}],
    }
    # One ad is too few for its pay to show.
    assert found["at"] == NOTHING | {"country": "at", "all": 1, "paid": 1, "currency": "EUR"}
    assert found["us"] == NOTHING | {"country": "us", "currency": "USD"}


def test_the_numbers_of_one_countrys_categories(store, clean_ads):
    add(clean_ads, {}, {"category": "sales-jobs"}, {"country": "at"})
    store.runs.insert_one({"_id": "r0001", "number": 1, "source": "adzuna", "state": "complete"})
    request = {"country": "de", "category": "it-jobs", "page": 1}
    store.pages.insert_one({"run": "r0001", "request": request, "body": {"count": 321}})
    answer = MarketReader(store, clean_ads).categories("de")
    assert (answer["country"], answer["credit"]) == ("de", CREDIT)
    assert [one["category"] for one in answer["categories"]] == list(CATEGORIES)
    found = {one["category"]: one for one in answer["categories"]}
    one = {"newest": 1, "all": 1, "paid": 1, "currency": "EUR"}
    assert found["it-jobs"] == NOTHING | one | {"category": "it-jobs", "on_adzuna": 321}
    assert found["sales-jobs"] == NOTHING | one | {"category": "sales-jobs", "on_adzuna": None}
    nothing = NOTHING | {"category": "travel-jobs", "on_adzuna": None, "currency": "EUR"}
    assert found["travel-jobs"] == nothing


def test_the_numbers_need_clean_ads(store, clean_ads):
    reader = MarketReader(store, clean_ads)
    for ask in (reader.countries, lambda: reader.categories("de")):
        with pytest.raises(NotReady) as problem:
            ask()
        line = "There are no clean ads yet. Run datapipeline run clean first."
        assert str(problem.value) == line

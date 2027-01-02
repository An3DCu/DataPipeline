"""The market numbers as an answer shows them. The pipelines are the ones run market uses."""

from typing import Any

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.analytics.market import CATEGORY, COUNTRY, market
from datapipeline.config import CATEGORIES, COUNTRIES, CURRENCIES
from datapipeline.raw.mongo import RawStore
from datapipeline.web.ads import CREDIT, check


def numbers(group: dict[str, Any], country: str) -> dict[str, Any]:
    """A group's numbers. Hidden pay is null. So is pay that nobody states."""
    return {
        "newest": group.get("newest", 0),
        "all": group.get("ads", 0),
        "paid": group.get("paid", 0),
        "currency": CURRENCIES[country],
        "lower": group.get("lower"),
        "middle": group.get("middle"),
        "upper": group.get("upper"),
        "skills": group.get("skills", []),
    }


class MarketReader:
    def __init__(self, store: RawStore, clean: CleanAds) -> None:
        self.store = store
        self.clean = clean

    def countries(self) -> dict[str, Any]:
        check(self.clean)
        groups = market(self.store, self.clean, COUNTRY)
        return {
            "countries": [
                {"country": code, **numbers(groups.get((code,), {}), code)} for code in COUNTRIES
            ],
            "no_country": self.clean.ads.count_documents({"country": None}),
            "credit": CREDIT,
        }

    def categories(self, country: str) -> dict[str, Any]:
        """`on_adzuna` is Adzuna's own number of ads in the category."""
        check(self.clean)
        groups = market(self.store, self.clean, CATEGORY)
        found = []
        for category in CATEGORIES:
            group = groups.get((country, category), {})
            own = {"category": category, "on_adzuna": group.get("total")}
            found.append(own | numbers(group, country))
        return {"country": country, "categories": found, "credit": CREDIT}

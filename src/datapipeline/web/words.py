"""The words of the pages. They turn codes, numbers and times into what a reader sees."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from datapipeline.config import COUNTRY_NAMES

COUNTRIES = {
    "de": "Germany",
    "at": "Austria",
    "nl": "the Netherlands",
    "gb": "the UK",
    "fr": "France",
    "pl": "Poland",
    "it": "Italy",
    "us": "the US",
}
CATEGORIES = {
    "accounting-finance-jobs": "Accounting and finance",
    "admin-jobs": "Admin",
    "charity-voluntary-jobs": "Charity and voluntary",
    "consultancy-jobs": "Consultancy",
    "creative-design-jobs": "Creative and design",
    "customer-services-jobs": "Customer services",
    "domestic-help-cleaning-jobs": "Domestic help and cleaning",
    "energy-oil-gas-jobs": "Energy, oil and gas",
    "engineering-jobs": "Engineering",
    "healthcare-nursing-jobs": "Healthcare and nursing",
    "hospitality-catering-jobs": "Hospitality and catering",
    "hr-jobs": "HR",
    "it-jobs": "IT",
    "legal-jobs": "Legal",
    "logistics-warehouse-jobs": "Logistics and warehouse",
    "maintenance-jobs": "Maintenance",
    "manufacturing-jobs": "Manufacturing",
    "other-general-jobs": "Other and general",
    "pr-advertising-marketing-jobs": "PR, advertising and marketing",
    "property-jobs": "Property",
    "retail-jobs": "Retail",
    "sales-jobs": "Sales",
    "scientific-qa-jobs": "Science and quality control",
    "social-work-jobs": "Social work",
    "teaching-jobs": "Teaching",
    "trade-construction-jobs": "Trade and construction",
    "travel-jobs": "Travel",
}
FIELDS = {
    "title": "title",
    "company": "company",
    "place": "place",
    "region": "region",
    "country": "country",
    "category": "category",
    "pay_min": "lowest pay",
    "pay_max": "highest pay",
    "currency": "currency",
    "pay_period": "pay period",
    "pay_is_estimate": "estimate mark",
    "is_remote": "remote mark",
    "contract_time": "contract time",
    "contract_type": "contract type",
    "posted_at": "posting date",
    "lat": "coordinates",
    "lon": "coordinates",
    "snippet": "text",
    "url": "link",
}
CONTRACTS = {
    "full_time": "Full time",
    "part_time": "Part time",
    "permanent": "Permanent",
    "contract": "Contract",
}
PERIODS = {"year": " a year", "month": " a month", "hour": " an hour"}
LICENSES = {"PD": "Public domain", "CC0": "CC0"}
SMALL = ("No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten")


def day(at: str) -> str:
    """The day of a time in an answer."""
    found = datetime.fromisoformat(at)
    return f"{found.day} {found:%B %Y}"


def listed(words: Sequence[str]) -> str:
    """One, two and three."""
    return " and ".join(part for part in (", ".join(words[:-1]), *words[-1:]) if part)


def number(value: float) -> str:
    """A whole number has no decimals. Small pay such as an hour's keeps two."""
    if value == round(value) or value >= 1000:
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def counted(amount: int) -> str:
    return SMALL[amount] if amount < len(SMALL) else f"{amount:,}"


def pay(ad: dict[str, Any]) -> str:
    low, high, currency = ad["pay_min"], ad["pay_max"], ad["currency"]
    if low is None and high is None:
        return "No pay stated"
    if low is None:
        amount = f"Up to {number(high)}"
    elif high is None:
        amount = f"From {number(low)}"
    elif low == high:
        amount = number(low)
    else:
        amount = f"{number(low)} to {number(high)}"
    return f"{amount}{f' {currency}' if currency else ''}{PERIODS.get(ad['pay_period'], '')}"


def where(ad: dict[str, Any]) -> str:
    """The company, the place and the country. What an ad doesn't have is left out.

    A place that ends with the country's name in any spelling doesn't get it again.
    """
    last = (ad["place"] or "").rsplit(",", 1)[-1].strip().lower()
    named = last and COUNTRY_NAMES.get(last) == ad["country"]
    country = None if named else COUNTRIES.get(ad["country"])
    return ", ".join(part for part in (ad["company"], ad["place"], country) if part)


def value(field: str, found: Any) -> str:
    """One value of a field as its page shows it. A time is a day."""
    if field == "country":
        return COUNTRIES.get(found, str(found))
    if field == "category":
        return CATEGORIES.get(found, str(found))
    if field in ("contract_time", "contract_type"):
        return CONTRACTS.get(found, str(found)).lower()
    if field == "posted_at":
        return day(found)
    return number(found) if isinstance(found, int | float) else str(found)

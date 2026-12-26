"""One shape for a job ad. Each ad is built from one Adzuna result."""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from datapipeline.config import CURRENCIES

SOURCE = "adzuna"

# Every ad read now carries every one of these fields. A value the source didn't send is None.
# Ads stored before salary_period existed can lack it.
AD_FIELDS = (
    "source",
    "source_id",
    "country",
    "category",
    "title",
    "company",
    "location",
    "area",
    "lat",
    "lon",
    "snippet",
    "salary_min",
    "salary_max",
    "currency",
    "salary_is_estimate",
    # year, month or hour. Adzuna never says which.
    "salary_period",
    "contract_time",
    "contract_type",
    "posted_at",
    "url",
)

# The fields a later sighting compares with the ad it updates.
TRACKED_FIELDS = AD_FIELDS[2:]


def ad_id(source: str, source_id: str) -> str:
    return f"{source}:{source_id}"


def _display_name(value: Any) -> str | None:
    if isinstance(value, dict):
        return value.get("display_name")
    return value


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _flag(value: Any) -> bool | None:
    """Adzuna sends salary_is_predicted as "1" or "0". Sometimes it sends a number."""
    if value is None or value == "":
        return None
    return str(value) == "1"


def _posted_at(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def ad_from_adzuna(result: dict[str, Any], country: str, requested_category: str) -> dict[str, Any]:
    """Builds the ad's fields from one Adzuna result.

    The category is the ad's own. The category the request asked for is the fallback.
    Fields the shape doesn't name stay out. The raw page keeps them.
    """
    location = result.get("location") or {}
    category = result.get("category") or {}
    ad = {
        "source": SOURCE,
        "source_id": str(result["id"]),
        "country": country,
        "category": category.get("tag") or requested_category,
        "title": result.get("title"),
        "company": _display_name(result.get("company")),
        "location": _display_name(location),
        "area": location.get("area") if isinstance(location, dict) else None,
        "lat": _number(result.get("latitude")),
        "lon": _number(result.get("longitude")),
        "snippet": result.get("description"),
        "salary_min": _number(result.get("salary_min")),
        "salary_max": _number(result.get("salary_max")),
        "currency": CURRENCIES[country],
        "salary_is_estimate": _flag(result.get("salary_is_predicted")),
        "contract_time": result.get("contract_time"),
        "contract_type": result.get("contract_type"),
        "posted_at": _posted_at(result.get("created")),
        "url": result.get("redirect_url"),
    }
    return {field: ad.get(field) for field in AD_FIELDS}


def _without_se(link: str | None) -> str | None:
    """An Adzuna link without its `se` part. Its value is new in every answer that has one."""
    if not link:
        return link
    parts = urlsplit(link)
    query = "&".join(part for part in parts.query.split("&") if not part.startswith("se="))
    return urlunsplit(parts._replace(query=query))


def changed_fields(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """The tracked fields whose value differs. Each maps to its old value.

    Adzuna's links are compared without their `se` part.
    """
    changed = {f: old.get(f) for f in TRACKED_FIELDS if old.get(f) != new.get(f)}
    if (
        "url" in changed
        and new.get("source") == SOURCE
        and _without_se(old.get("url")) == _without_se(new.get("url"))
    ):
        del changed["url"]
    return changed

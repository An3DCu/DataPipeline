"""The five clean tables. Each one gets its rows from the clean ads and the dropped ones."""

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any

from datapipeline.clean.merge import CleanAd, Copy, Dropped
from datapipeline.clean.skills import find_skills

# A table comes after the ones it points at. {p} is the prefix and {s} the suffix of every name.
TABLES = {
    "ads": """
        id VARCHAR(255) NOT NULL PRIMARY KEY,
        title TEXT NOT NULL,
        company VARCHAR(255) NOT NULL,
        place VARCHAR(255),
        region VARCHAR(255),
        country CHAR(2),
        category VARCHAR(40) NOT NULL,
        pay_min DECIMAL(12, 2),
        pay_max DECIMAL(12, 2),
        currency CHAR(3),
        pay_period VARCHAR(5),
        pay_is_estimate BOOLEAN,
        is_remote BOOLEAN,
        contract_time VARCHAR(20),
        contract_type VARCHAR(20),
        posted_at DATETIME(3),
        lat DECIMAL(9, 6),
        lon DECIMAL(9, 6),
        snippet TEXT,
        url TEXT,
        source VARCHAR(20) NOT NULL,
        first_run VARCHAR(10) NOT NULL,
        last_run VARCHAR(10) NOT NULL,
        newest_run VARCHAR(10),
        INDEX (country, category)
    """,
    "ad_copies": """
        raw_id VARCHAR(255) NOT NULL PRIMARY KEY,
        ad_id VARCHAR(255) NOT NULL,
        source VARCHAR(20) NOT NULL,
        first_run VARCHAR(10) NOT NULL,
        last_run VARCHAR(10) NOT NULL,
        posted_at DATETIME(3),
        url TEXT,
        kept BOOLEAN NOT NULL,
        merged_by VARCHAR(20),
        FOREIGN KEY (ad_id) REFERENCES `{p}ads{s}` (id)
    """,
    "ad_steps": """
        raw_id VARCHAR(255) NOT NULL,
        step INT NOT NULL,
        rule VARCHAR(40) NOT NULL,
        field VARCHAR(20) NOT NULL,
        before_value TEXT,
        after_value TEXT,
        from_id VARCHAR(255),
        PRIMARY KEY (raw_id, step)
    """,
    "ad_skills": """
        ad_id VARCHAR(255) NOT NULL,
        skill VARCHAR(40) NOT NULL,
        kind VARCHAR(10) NOT NULL,
        raw_id VARCHAR(255) NOT NULL,
        found_in VARCHAR(10) NOT NULL,
        matched VARCHAR(255) NOT NULL,
        PRIMARY KEY (ad_id, skill),
        FOREIGN KEY (ad_id) REFERENCES `{p}ads{s}` (id),
        FOREIGN KEY (raw_id) REFERENCES `{p}ad_copies{s}` (raw_id)
    """,
    "dropped_ads": """
        raw_id VARCHAR(255) NOT NULL PRIMARY KEY,
        source VARCHAR(20) NOT NULL,
        reason VARCHAR(40) NOT NULL
    """,
}

# The clean ad's own fields in the order of the table. region is worked out from the area.
AD_COLUMNS = (
    "title",
    "company",
    "place",
    "region",
    "country",
    "category",
    "pay_min",
    "pay_max",
    "currency",
    "pay_period",
    "pay_is_estimate",
    "is_remote",
    "contract_time",
    "contract_type",
    "posted_at",
    "lat",
    "lon",
    "snippet",
    "url",
    "source",
)

# The decimals MySQL keeps. Both stores get the rounded value. Otherwise they'd differ.
DECIMALS = {"pay_min": 2, "pay_max": 2, "lat": 6, "lon": 6}


def region(area: list[str] | None) -> str | None:
    """The entry right under the country in Adzuna's area."""
    return area[1] if area and len(area) > 1 else None


def utc(at: datetime | None) -> datetime | None:
    """MySQL's DATETIME holds no time zone. Every time in the tables is UTC."""
    return at.astimezone(UTC).replace(tzinfo=None) if at else None


def as_text(value: Any) -> str | None:
    """A step's value as plain text. An empty one stays NULL."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return str(utc(value))
    return str(value).removesuffix(".0") if isinstance(value, float) else str(value)


def _step_rows(copy: Copy) -> Iterator[tuple]:
    for number, step in enumerate(copy.steps, 1):
        field, before, after = step.field, step.before, step.after
        if field == "area":
            field, before, after = "region", region(before), region(after)
        yield copy.id, number, step.rule, field, as_text(before), as_text(after), step.from_id


def table_rows(ads: Iterable[CleanAd], dropped: Iterable[Dropped]) -> dict[str, list[tuple]]:
    """Every table's rows. The values stand in the order of the table's columns."""
    rows: dict[str, list[tuple]] = {name: [] for name in TABLES}
    for clean in ads:
        values = {**clean.ad, "region": region(clean.ad["area"])}
        values["posted_at"] = utc(values["posted_at"])
        for name, places in DECIMALS.items():
            if values[name] is not None:
                values[name] = round(values[name], places)
        fields = (values[column] for column in AD_COLUMNS)
        runs = clean.first_run, clean.last_run, clean.newest_run
        rows["ads"].append((clean.id, *fields, *runs))
        for copy in clean.copies:
            rows["ad_copies"].append(
                (
                    copy.id,
                    clean.id,
                    copy.ad["source"],
                    copy.first_run,
                    copy.last_run,
                    utc(copy.ad["posted_at"]),
                    copy.ad["url"],
                    copy.merged_by is None,
                    copy.merged_by,
                )
            )
            rows["ad_steps"].extend(_step_rows(copy))
        for found in find_skills(clean):
            name, kind = found.skill.name, found.skill.kind
            skill = (clean.id, name, kind, found.raw_id, found.found_in, found.matched)
            rows["ad_skills"].append(skill)
    for drop in dropped:
        rows["dropped_ads"].append((drop.copy.id, drop.copy.ad["source"], drop.reason))
        rows["ad_steps"].extend(_step_rows(drop.copy))
    return rows

"""clean.ads in MongoDB. It holds the same clean ads as MySQL with their skills inside."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC
from decimal import Decimal
from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

from datapipeline.tables.schema import AD_COLUMNS

COLUMNS = ("_id", *AD_COLUMNS, "first_run", "last_run", "newest_run")
MARKS = ("pay_is_estimate", "is_remote")


def ad_documents(
    ads: Iterable[Sequence[Any]], copies: Iterable[str], skills: Iterable[tuple[str, str]]
) -> list[dict[str, Any]]:
    """One document for each row of the ads table.

    `copies` names the clean ad of every copy. `skills` holds pairs of a clean ad and a skill.
    The values get the types MongoDB gives back. Rows from both stores then compare equal.
    """
    count = Counter(copies)
    named = defaultdict(list)
    for ad_id, skill in skills:
        named[ad_id].append(skill)
    found = []
    for row in ads:
        ad = dict(zip(COLUMNS, row, strict=True))
        for name, value in ad.items():
            if isinstance(value, Decimal):
                ad[name] = float(value)
        for name in MARKS:
            ad[name] = None if ad[name] is None else bool(ad[name])
        if ad["posted_at"] is not None:
            ad["posted_at"] = ad["posted_at"].replace(tzinfo=UTC)
        found.append(ad | {"copies": count[ad["_id"]], "skills": sorted(named[ad["_id"]])})
    return found


def differing(one: Iterable[Mapping[str, Any]], other: Iterable[Mapping[str, Any]]) -> int:
    """How many ads aren't the same in both. An ad that's missing on one side counts too."""
    left, right = ({ad["_id"]: ad for ad in ads} for ads in (one, other))
    return sum(left.get(key) != right.get(key) for key in left.keys() | right.keys())


class CleanAds:
    def __init__(self, db: Database, prefix: str = "clean") -> None:
        self.ads = db[f"{prefix}.ads"]
        self.new = db[f"{prefix}.ads_new"]

    def problem(self) -> str | None:
        """The words when run clean has to run first. None when the ads can be used."""
        ad = self.ads.find_one()
        if ad is None:
            return "There are no clean ads yet. Run datapipeline run clean first."
        if "newest_run" not in ad:
            return "clean.ads was built by an older version. Run datapipeline run clean again."
        return None

    def stamp(self) -> str:
        """MongoDB's own id for clean.ads. Every rebuild gives it a new one."""
        found = self.ads.database.list_collections(filter={"name": self.ads.name})
        return next((one["info"]["uuid"].hex() for one in found), "")

    def fill(self, ads: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """Writes the new ads beside the old ones and reads them back."""
        self.new.drop()
        self.new.create_index([("country", ASCENDING), ("category", ASCENDING)])
        if ads:
            self.new.insert_many(ads)
        return list(self.new.find())

    def discard(self) -> None:
        self.new.drop()

    def swap(self) -> None:
        self.new.rename(self.ads.name, dropTarget=True)

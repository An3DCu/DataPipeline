"""One clean ad as an answer shows it. The ad's own answer adds its skills and its trail."""

from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import datetime
from typing import Any

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.clean.merge import NO_COMPANY, NO_TITLE, NO_TITLE_NO_COMPANY, by_id, run_number
from datapipeline.clean.rules import CLEAN_NAMES
from datapipeline.raw.files import names_of
from datapipeline.raw.mongo import RawStore
from datapipeline.tables.mysql import CleanTables
from datapipeline.tables.schema import region

CREDIT = {"name": "The Adzuna API", "url": "https://www.adzuna.co.uk/"}

# The fields an answer takes over from clean.ads as they are.
SHOWN = (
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
    "snippet",
    "source",
    "url",
)
REASONS = {
    NO_TITLE: "It has no title.",
    NO_COMPANY: "It names no company.",
    NO_TITLE_NO_COMPANY: "It has no title and names no company.",
}


class NotReady(Exception):
    """Something has to run or start first. The message says what."""


class NoAd(Exception):
    """No clean ad has this id. The message says why."""


class Moved(Exception):
    """The ad went into another one."""

    def __init__(self, ad_id: str) -> None:
        super().__init__(ad_id)
        self.ad_id = ad_id


def plain(value: Any) -> Any:
    """A time as text in UTC. Every other value stays as it is."""
    return f"{value:%Y-%m-%dT%H:%M:%SZ}" if isinstance(value, datetime) else value


def ad_answer(ad: dict[str, Any], days: dict[str, str]) -> dict[str, Any]:
    """A clean ad. `days` gives the day of every run."""
    return {
        "id": ad["_id"],
        **{name: plain(ad[name]) for name in SHOWN},
        "newest": ad["newest_run"] is not None,
        "last_seen": days.get(ad["last_run"]),
    }


def changes(changed: dict[str, Any]) -> dict[str, Any]:
    """The old values under the names the tables use. Of Adzuna's area only the region shows."""
    found = {CLEAN_NAMES.get(name, name): plain(value) for name, value in changed.items()}
    if "area" in found:
        found["region"] = region(found.pop("area"))
    return found


def check(clean: CleanAds) -> None:
    problem = clean.problem()
    if problem:
        raise NotReady(problem)


class AdReader:
    """`open_tables` connects to MySQL. Every answer gets a connection of its own."""

    def __init__(
        self, store: RawStore, clean: CleanAds, open_tables: Callable[[], CleanTables]
    ) -> None:
        self.store = store
        self.clean = clean
        self.open_tables = open_tables

    def answer(self, ad_id: str) -> dict[str, Any]:
        """The ad with its trail. Raises Moved for a merged one and NoAd for any other id."""
        check(self.clean)
        tables = self.open_tables()
        with closing(tables.connection):
            kept = tables.ad_of(ad_id)
            if kept is None:
                reason = tables.reason_of(ad_id)
                if reason is None:
                    raise NoAd(f"There is no ad {ad_id}.")
                raise NoAd(f"{ad_id} was dropped. {REASONS[reason]}")
            if kept != ad_id:
                raise Moved(kept)
            rows = tables.copies_of(ad_id)
        ad = self.clean.ads.find_one({"_id": ad_id})
        if ad is None:
            # The stores hold different rebuilds for a moment while run clean swaps them.
            raise NoAd(f"There is no ad {ad_id}.")
        answer = ad_answer(ad, self.store.run_days())
        return answer | {"skills": ad["skills"], "copies": self._copies(rows)}

    def _copies(self, rows: Iterable[tuple]) -> list[dict[str, Any]]:
        """The kept copy first. The others follow in the order that run clean merged them."""
        copies: dict[str, dict[str, Any]] = {}
        order = {}
        for raw_id, _, first_run, posted, kept, merged_by, *step in rows:
            if raw_id not in copies:
                copies[raw_id] = {
                    "id": raw_id,
                    "kept": bool(kept),
                    "merged_by": merged_by,
                    "steps": [],
                    "seen": [],
                    "rereads": [],
                }
                order[raw_id] = (
                    not kept,
                    run_number(first_run),
                    posted is None,
                    posted or datetime.min,
                    by_id(raw_id),
                )
            if step[0] is not None:
                names = ("rule", "field", "before", "after", "from_id")
                copies[raw_id]["steps"].append(dict(zip(names, step, strict=True)))
        for raw in self.store.ads.find({"_id": {"$in": list(copies)}}, {"source": 1, "trail": 1}):
            copies[raw["_id"]] |= self._looks(raw)
        return [copies[raw_id] for raw_id in sorted(copies, key=order.__getitem__)]

    def _looks(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Every time a raw ad was seen and every time its stored page was read again."""
        sightings, rereads = raw["trail"]["sightings"], raw["trail"].get("rereads", [])
        pages = {one["raw_page"] for one in (*sightings, *rereads)}
        names = names_of(self.store, raw["source"], pages)

        def look(one: dict[str, Any]) -> dict[str, Any]:
            return {
                "run": one["run"],
                "at": plain(one["at"]),
                "file": names.get(one["raw_page"]),
                "changed": changes(one.get("changed", {})),
                "read_from": one.get("read_from"),
                "estimated": one.get("estimated", []),
            }

        return {
            "seen": [look(one) | {"sha256": one["page_sha256"]} for one in sightings],
            "rereads": [look(one) | {"added": one.get("added", False)} for one in rereads],
        }

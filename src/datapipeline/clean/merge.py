"""Merges the copies of a job and drops ads without a title or a company.

Copies inside one source merge first. Two sources are compared after that. Every merge and
every drop keeps its reason. The order of the raw ads makes no difference.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from datapipeline.clean.rules import Step, clean_ad
from datapipeline.config import COUNTRY_NAMES
from datapipeline.sources import workingnomads

SAME_PLACE = "same_place"
SAME_TEXT = "same_text"
OTHER_SOURCE = "other_source"

NO_TITLE = "no_title"
NO_COMPANY = "no_company"
NO_TITLE_NO_COMPANY = "no_title_no_company"

PAY = ("pay_min", "pay_max", "currency", "pay_period", "pay_is_estimate")
# An ad takes one of these from another copy only when it has none of its values.
PIECES = (
    ("place", "area"),
    ("lat", "lon"),
    ("snippet",),
    ("contract_time",),
    ("contract_type",),
    ("is_remote",),
    ("posted_at",),
    ("url",),
)

# + and # stay so that C, C++ and C# differ.
UNEVEN = re.compile(r"(?:[^\w+#]|_)+")


@dataclass(frozen=True)
class Copy:
    """One raw ad after the cleaning rules. The kept copy has no `merged_by`.

    `runs` names every run that saw it.
    """

    id: str
    first_run: str
    last_run: str
    ad: Mapping[str, Any]
    steps: tuple[Step, ...]
    merged_by: str | None = None
    runs: frozenset[str] = frozenset()


@dataclass(frozen=True)
class CleanAd:
    """One job in one place. The first copy is the kept one.

    `newest_run` names the run that makes the ad a newest one. An older ad has none.
    """

    id: str
    first_run: str
    last_run: str
    ad: Mapping[str, Any]
    copies: tuple[Copy, ...]
    newest_run: str | None = None


@dataclass(frozen=True)
class Dropped:
    copy: Copy
    reason: str


def even(text: str | None) -> str:
    """The text without case, spaces and punctuation differences."""
    return UNEVEN.sub(" ", text or "").casefold().strip()


def run_number(run_id: str) -> int:
    return int(run_id[1:])


def _by_id(copy: Copy) -> tuple:
    """Numbers compare as numbers. They come before every other id."""
    number = copy.id.split(":", 1)[1]
    return (0, int(number), copy.id) if number.isdecimal() else (1, 0, copy.id)


def keep_order(copy: Copy) -> tuple:
    """The earliest run comes first. The posting date and the id break ties."""
    posted = copy.ad["posted_at"]
    return (
        run_number(copy.first_run),
        posted is None,
        posted.timestamp() if posted else 0,
        _by_id(copy),
    )


def _link_order(copy: Copy) -> tuple:
    """The copy seen last comes first. The latest posting date and the lowest id break ties."""
    posted = copy.ad["posted_at"]
    return (
        -run_number(copy.last_run),
        posted is None,
        -posted.timestamp() if posted else 0,
        _by_id(copy),
    )


def names_a_town(ad: Mapping[str, Any]) -> bool:
    """False when the place is empty or only names one of the 8 countries.

    It's always False for the job board. That one names countries and regions but never a town.
    Adzuna's area has one entry when it knows only the country.
    """
    if ad["source"] == workingnomads.SOURCE or not even(ad["place"]):
        return False
    return even(ad["place"]) not in COUNTRY_NAMES and len(ad["area"] or ()) != 1


def has_pay(ad: Mapping[str, Any]) -> bool:
    return ad["pay_min"] is not None or ad["pay_max"] is not None


def stated_pay(ad: Mapping[str, Any]) -> tuple | None:
    """The pay an ad states. An estimate isn't stated."""
    if not has_pay(ad) or ad["pay_is_estimate"]:
        return None
    return ad["pay_min"], ad["pay_max"], ad["currency"], ad["pay_period"]


def _drop_reason(ad: Mapping[str, Any]) -> str | None:
    if ad["title"] and ad["company"]:
        return None
    if ad["title"]:
        return NO_COMPANY
    return NO_TITLE if ad["company"] else NO_TITLE_NO_COMPANY


def _split_by_pay(groups: list[list[Copy]]) -> list[list[list[Copy]]]:
    """Sorts groups of copies into sets that may merge.

    Stated pay that differs keeps them apart. A group without stated pay then stays alone.
    """
    by_pay = defaultdict(list)
    for group in groups:
        by_pay[next((pay for copy in group if (pay := stated_pay(copy.ad))), None)].append(group)
    unpaid = by_pay.pop(None, [])
    if len(by_pay) <= 1:
        return [groups]
    return [*by_pay.values(), *([group] for group in unpaid)]


def _inside_a_source(copies: Iterable[Copy]) -> list[list[Copy]]:
    """Merges the copies with the same title, company and place. Each list is one job."""
    jobs, matches = [], defaultdict(list)
    for copy in copies:
        ad = copy.ad
        title, company, text = even(ad["title"]), even(ad["company"]), even(ad["snippet"])
        town = names_a_town(ad)
        if not title or not company or not (town or text):
            jobs.append([copy])
            continue
        key = (ad["source"], title, company, even(ad["place"]), ad["country"])
        matches[key, None if town else text].append([copy])
    for (_, text), found in matches.items():
        reason = SAME_PLACE if text is None else SAME_TEXT
        jobs.extend(_joined(groups, reason) for groups in _split_by_pay(found))
    return jobs


def _across_sources(jobs: list[list[Copy]]) -> list[list[Copy]]:
    """Merges two sources' ads with the same title, company and country.

    A source with more than one such ad is left out. Nobody can tell which of them it is.
    """
    merged, matches = [], defaultdict(lambda: defaultdict(list))
    for job in jobs:
        ad = job[0].ad
        key = (even(ad["title"]), even(ad["company"]), ad["country"])
        if all(key):
            matches[key][ad["source"]].append(job)
        else:
            merged.append(job)
    for sources in matches.values():
        single = [found[0] for found in sources.values() if len(found) == 1]
        merged.extend(job for found in sources.values() if len(found) > 1 for job in found)
        merged.extend(_joined(groups, OTHER_SOURCE) for groups in _split_by_pay(single) if groups)
    return merged


def _joined(groups: list[list[Copy]], reason: str) -> list[Copy]:
    """One job from several groups. The first copy of all is the kept one. It needs no reason."""
    first, *rest = sorted(groups, key=lambda group: keep_order(group[0]))
    moved = [replace(copy, merged_by=copy.merged_by or reason) for group in rest for copy in group]
    return sorted([*first, *moved], key=keep_order)


def _newest_link(copies: list[Copy]) -> Copy | None:
    """The copy whose link the clean ad takes. None means that the kept copy's link stays.

    Only copies from the kept copy's source count. A copy without a link is passed over.
    """
    kept = copies[0]
    linked = [c for c in copies if c.ad["source"] == kept.ad["source"] and c.ad["url"]]
    if not linked:
        return None
    newest = min(linked, key=_link_order)
    return None if kept in linked and kept.last_run == newest.last_run else newest


def _newest_run(copies: list[Copy], last_runs: Mapping[str, str]) -> str | None:
    """The run that makes a job a newest one. Seeing one of its copies is enough.

    `last_runs` names each source's last complete run. A source without one counts whole.
    """
    found = []
    for copy in copies:
        run = last_runs.get(copy.ad["source"])
        if run is None:
            found.append(copy.last_run)
        elif run in copy.runs:
            found.append(run)
    return max(found, key=run_number, default=None)


def _clean_ad(copies: list[Copy], last_runs: Mapping[str, str]) -> CleanAd:
    """The kept copy's values. Its gaps are filled from the next copies in order.

    The link is the only value a newer copy replaces.
    """
    kept, *others = copies
    ad, steps = dict(kept.ad), list(kept.steps)

    def take(rule: str, fields: Iterable[str], donor: Copy) -> None:
        for field in fields:
            if ad[field] != donor.ad[field]:
                steps.append(Step(rule, field, ad[field], donor.ad[field], donor.id))
                ad[field] = donor.ad[field]

    if stated_pay(ad) is None:
        stated = next((copy for copy in others if stated_pay(copy.ad)), None)
        if has_pay(ad):
            if stated:
                take("stated_pay", PAY, stated)
        elif donor := stated or next((copy for copy in others if has_pay(copy.ad)), None):
            take("fill_gap", PAY, donor)
    for fields in PIECES:
        if all(ad[field] is None for field in fields):
            donor = next((c for c in others if any(c.ad[f] is not None for f in fields)), None)
            if donor:
                take("fill_gap", fields, donor)
    if newest := _newest_link(copies):
        take("newest_link", ("url",), newest)
    return CleanAd(
        id=kept.id,
        first_run=kept.first_run,
        last_run=max((copy.last_run for copy in copies), key=run_number),
        ad=ad,
        copies=(replace(kept, steps=tuple(steps)), *others),
        newest_run=_newest_run(copies, last_runs),
    )


def merge(
    raw_ads: Iterable[Mapping[str, Any]], last_runs: Mapping[str, str] | None = None
) -> tuple[list[CleanAd], list[Dropped]]:
    """Cleans the raw ads, drops the unusable ones and merges the copies of each job.

    `last_runs` names the last complete run of each source that has sweeps or crawls.
    """
    copies, dropped = [], []
    for raw in raw_ads:
        cleaned = clean_ad(raw)
        copy = Copy(
            raw["_id"],
            raw["first_seen"],
            raw["last_seen"],
            cleaned.ad,
            cleaned.steps,
            runs=frozenset(sighting["run"] for sighting in raw["trail"]["sightings"]),
        )
        reason = _drop_reason(copy.ad)
        if reason:
            dropped.append(Dropped(copy, reason))
        else:
            copies.append(copy)
    jobs = _across_sources(_inside_a_source(copies))
    ads = sorted(
        (_clean_ad(job, last_runs or {}) for job in jobs),
        key=lambda clean: keep_order(clean.copies[0]),
    )
    return ads, sorted(dropped, key=lambda drop: keep_order(drop.copy))

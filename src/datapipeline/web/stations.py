"""An ad's trail as stations on a line. The pages draw them in this order.

The line starts where the kept copy was collected. The other copies come in on a branch. They
join before the clean ad takes values from them.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from datapipeline.clean.tables import YEARLY_PAY
from datapipeline.sources import workingnomads
from datapipeline.web import words

MAIN, COPY, JOIN, END = "main", "copy", "join", "end"

# The rule that merged a copy and what the copy shares with the kept one.
SAME = {
    "same_place": "Title, company and place are the same.",
    "same_text": "Title, company and text are the same.",
    "other_source": "Title, company and country are the same.",
}
RULES = {
    "title_gender_marker": "The title lost its marker",
    "title_tidy": "The title was tidied",
    "title_capitals": "The title lost its capitals",
    "category_table": "The category got Adzuna's name",
    "pay_zero": "The lowest pay of 0 was emptied",
    "pay_year_range": "The pay counts as a year's pay",
    "remote_title": "Its title says that it's remote",
    "remote_job_board": "Working Nomads lists remote jobs only",
    "stated_pay": "Stated pay replaced the estimate",
    "newest_link": "The link is the newest one",
}
# These two rules can change any field. Their stations name the fields.
ANY_FIELD = {"text_cleanup": "cleaned up", "fill_gap": "filled in"}
# These say nothing that another field doesn't say already.
QUIET = ("pay_is_estimate", "region")
# The old value of these is long or means little to a reader.
LONG = ("snippet", "url", "lat", "lon")


@dataclass
class Station:
    """`branch` says how the branch runs past it. It starts, passes, ends or isn't there."""

    kind: str
    title: str
    lines: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    branch: str = ""


def _first_big(text: str) -> str:
    return text[:1].upper() + text[1:]


def _named(fields: Iterable[str]) -> list[str]:
    """Each field under its plain name. Both coordinates share one."""
    return list(dict.fromkeys(f"the {words.FIELDS[name]}" for name in fields))


def changes(old: dict[str, Any]) -> list[str]:
    """What a look found different. `old` holds the values from before."""
    told = {name: value for name, value in old.items() if name not in QUIET}
    empty = _named(name for name, value in told.items() if value is None)
    lines = [f"{_first_big(words.listed(empty))} had been empty."] if empty else []
    stated = {name: value for name, value in told.items() if value is not None}
    for name, value in stated.items():
        if name not in LONG:
            lines.append(f"The {words.FIELDS[name]} had been {words.value(name, value)}.")
    for name in _named(name for name in stated if name in LONG):
        lines.append(f"{_first_big(name)} had been different.")
    return lines


def _files(looks: Iterable[dict[str, Any]]) -> list[str]:
    """The raw files and the start of their hashes. The API has the whole ones."""
    notes = []
    for look in looks:
        notes += [look["file"]] if look["file"] else []
        notes += [f"sha256 {look['sha256'][:12]}…"] if look.get("sha256") else []
    return notes


def _how_read(look: dict[str, Any]) -> list[str]:
    """Only a job page without a data block is read from its text."""
    if look["read_from"] != "html":
        return []
    lines = ["The page had no data block. Its text was read."]
    if look["estimated"]:
        names = words.listed(_named(look["estimated"]))
        verb = "was" if len(look["estimated"]) == 1 else "were"
        lines.append(f"{_first_big(names)} {verb} worked out from it.")
    return lines


def _added(copy: dict[str, Any], look: dict[str, Any]) -> str:
    stored = "page" if copy["id"].startswith(f"{workingnomads.SOURCE}:") else "file"
    return f"Run {look['run']} read the stored {stored} again and found this ad."


def _looks(copy: dict[str, Any]) -> list[Station]:
    """The kept copy's own way. It was collected, seen again and read again."""
    found = []
    for number, look in enumerate(copy["seen"]):
        title = "Seen again on" if number else "Collected on"
        lines = [f"Run {look['run']}.", *_how_read(look), *changes(look["changed"])]
        station = Station(MAIN, f"{title} {words.day(look['at'])}", lines, _files([look]))
        found.append((look["at"], station))
    for look in copy["rereads"]:
        if look["added"]:
            title, lines = "Added on", [_added(copy, look)]
        else:
            title, lines = "Read again on", [f"Run {look['run']}.", *changes(look["changed"])]
        found.append((look["at"], Station(MAIN, f"{title} {words.day(look['at'])}", lines)))
    return [station for _, station in sorted(found, key=lambda pair: pair[0])]


def _copy(copy: dict[str, Any]) -> Station:
    """Another copy with everything that happened to it before it joined."""
    first, *later = copy["seen"]
    lines = [f"{copy['id']} in run {first['run']}.", *_how_read(first)]
    for look in later:
        lines += [f"Seen again in run {look['run']}.", *_how_read(look), *changes(look["changed"])]
    for look in copy["rereads"]:
        again = f"Read again in run {look['run']}."
        lines += [_added(copy, look)] if look["added"] else [again, *changes(look["changed"])]
    rules = list(dict.fromkeys(step["rule"] for step in copy["steps"]))
    if rules:
        lines.append(f"It went through {words.listed(rules)}.")
    title = f"A copy came in on {words.day(first['at'])}"
    return Station(COPY, title, lines, _files(copy["seen"]))


def _step_lines(rule: str, steps: list[dict[str, Any]], currency: str | None) -> list[str]:
    if rule == "pay_year_range" and currency in YEARLY_PAY:
        low, high = YEARLY_PAY[currency]
        return [f"It lies between {low:,} and {high:,} {currency}."]
    if rule == "remote_job_board":
        return ["The ad counts as remote."]
    if steps[0]["from_id"]:
        return [f"It comes from {steps[0]['from_id']}."]
    lines = []
    for step in steps:
        name, before, after = step["field"], step["before"], step["after"]
        if name in ("title", "company", "place", "category") and before and after:
            old, new = (words.value(name, value) for value in (before, after))
            lines.append(f"“{old}” became “{new}”.")
        elif name == "category":
            lines.append("It had been empty.")
    return lines


def _cleaning(steps: list[dict[str, Any]], currency: str | None) -> list[Station]:
    """One station for each rule. A rule that changed several fields at once has one too."""
    stations = []
    for (rule, _), group in groupby(steps, key=lambda step: (step["rule"], step["from_id"])):
        same = list(group)
        if rule in ANY_FIELD:
            fields = [step["field"] for step in same]
            names = _named(name for name in fields if name not in QUIET) or _named(fields)
            verb = "was" if len(names) == 1 and names != ["the coordinates"] else "were"
            title = f"{_first_big(words.listed(names))} {verb} {ANY_FIELD[rule]}"
        else:
            title = RULES.get(rule, rule)
        lines = _step_lines(rule, same, currency)
        stations.append(Station(MAIN, title, lines, [f"Rule {rule}"]))
    return stations


def _join(copies: list[dict[str, Any]]) -> Station:
    rules = list(dict.fromkeys(copy["merged_by"] for copy in copies))
    title = f"{len(copies)} {'copy' if len(copies) == 1 else 'copies'} joined"
    notes = [f"{'Rule' if len(rules) == 1 else 'Rules'} {words.listed(rules)}"]
    return Station(JOIN, title, [SAME[rule] for rule in rules], notes)


def stations(answer: dict[str, Any]) -> list[Station]:
    """The line of one ad. `answer` is what the API gives for it."""
    kept, *others = answer["copies"]
    own = [step for step in kept["steps"] if not step["from_id"]]
    taken = [step for step in kept["steps"] if step["from_id"]]
    line = _looks(kept)
    start = len(line)
    line += [_copy(copy) for copy in others]
    line += _cleaning(own, answer["currency"])
    if others:
        for station in line[start:]:
            station.branch = "passes"
        line[start].branch = "starts"
        line.append(_join(others))
        line[-1].branch = "ends"
    line += _cleaning(taken, answer["currency"])
    return [*line, Station(END, "The clean ad", [answer["id"]])]


def summary(answer: dict[str, Any]) -> str:
    amount = len(answer["copies"])
    return f"{words.counted(amount)} raw {'ad' if amount == 1 else 'ads'} became one clean ad."

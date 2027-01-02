"""The numbers behind the charts. The templates draw them as SVG in shares of the width."""

from math import ceil, floor, log10
from typing import Any

from datapipeline.web import words

GRID_SKILLS = 10
TOP_SKILLS = 10
# The shades of the grid. page.css gives each one a color and a color for its text.
SHADES = 9
# A bar ends here at most. Its number needs the rest of the width.
WIDEST = 84


def ticks(low: float, high: float) -> list[int]:
    """Round numbers from below the lowest value to above the highest. There are 8 at most."""
    # Equal values get a scale of their own size.
    size = 10 ** floor(log10(max(high - low, high / 10, 1)))
    for step in (size / 5, size / 2, size, size * 2, size * 5):
        first, last = floor(low / step), ceil(high / step)
        if last - first <= 7:
            return [round(place * step) for place in range(first, max(last, first + 1) + 1)]
    raise AssertionError("The widest step covers ten times the distance.")


def pay_chart(categories: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The middle half of each category's pay. The best paid comes first. None without pay."""
    paid = [one for one in categories if one["middle"] is not None]
    hidden = [words.CATEGORIES[one["category"]] for one in categories if one["middle"] is None]
    if not paid:
        return None
    scale = ticks(min(one["lower"] for one in paid), max(one["upper"] for one in paid))

    def share(value: float) -> float:
        return round((value - scale[0]) / (scale[-1] - scale[0]) * 100, 2)

    rows = [
        {
            "name": words.CATEGORIES[one["category"]],
            "paid": one["paid"],
            **{name: words.number(round(one[name])) for name in ("lower", "middle", "upper")},
            "start": share(one["lower"]),
            "width": round(share(one["upper"]) - share(one["lower"]), 2),
            "dot": share(one["middle"]),
        }
        for one in sorted(paid, key=lambda one: -one["middle"])
    ]
    marks = [{"label": f"{value:,}", "at": share(value)} for value in scale]
    return {"rows": rows, "ticks": marks, "hidden": hidden}


def bars(pairs: list[tuple[str, int]]) -> list[dict[str, Any]]:
    """Bars against the longest one. The biggest comes first."""
    top = max((amount for _, amount in pairs), default=0)
    return [
        {"name": name, "amount": f"{amount:,}", "width": round(amount / top * WIDEST, 2)}
        for name, amount in sorted(pairs, key=lambda pair: (-pair[1], pair[0]))
    ]


def grid(countries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The skills that most ads name and how many ads in 1,000 name them in each country."""
    total: dict[str, int] = {}
    for one in countries:
        for skill in one["skills"]:
            total[skill["skill"]] = total.get(skill["skill"], 0) + skill["ads"]
    top = sorted(total, key=lambda name: (-total[name], name))[:GRID_SKILLS]
    shares = {
        (one["country"], skill["skill"]): skill["ads"] / one["all"] * 1000
        for one in countries
        for skill in one["skills"]
    }
    most = max((share for (_, name), share in shares.items() if name in top), default=0)
    rows = []
    for name in top:
        cells = []
        for one in countries:
            share = shares.get((one["country"], name))
            shade = 0 if share is None else max(1, ceil(share / most * SHADES))
            cells.append({"text": "-" if share is None else f"{share:,.0f}", "shade": shade})
        rows.append({"name": name, "cells": cells})
    return rows

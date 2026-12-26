"""The market numbers as MongoDB pipelines.

The counts, the pay and the skills come from clean.ads. Adzuna's own total for a category comes
from the raw pages. Every number is for a country or for one of its categories.
"""

from typing import Any

from pymongo.collection import Collection

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.config import CURRENCIES
from datapipeline.raw.mongo import RawStore
from datapipeline.runs import COMPLETE
from datapipeline.schema import SOURCE as ADZUNA

# A group's pay shows from this many ads. No company may state more than half of them.
LEAST_PAID = 10
# A skill shows from this many ads.
LEAST_SKILLED = 5

COUNTRY = ("country",)
CATEGORY = ("country", "category")

Group = tuple[str, ...]


def _key(fields: Group) -> dict[str, str]:
    return {field: f"${field}" for field in fields}


def _same_key(fields: Group) -> dict[str, str]:
    """The key of an earlier $group stage without what else it held."""
    return {field: f"$_id.{field}" for field in fields}


def count_ads(fields: Group) -> list[dict[str, Any]]:
    """All ads and the newest ones among them."""
    is_newest = {"$cond": [{"$eq": ["$newest_run", None]}, 0, 1]}
    return [
        {"$match": {"country": {"$ne": None}}},
        {"$group": {"_id": _key(fields), "ads": {"$sum": 1}, "newest": {"$sum": is_newest}}},
    ]


def _quarter(share: float) -> dict[str, Any]:
    """The value at a share of the sorted pays. Between two pays it's worked out exactly.

    MongoDB 8.0's own $percentile only estimates it.
    """
    at = {"$multiply": [{"$subtract": [{"$size": "$pays"}, 1]}, share]}
    low = {"$arrayElemAt": ["$pays", {"$toInt": {"$floor": "$$at"}}]}
    high = {"$arrayElemAt": ["$pays", {"$toInt": {"$ceil": "$$at"}}]}
    part = {"$subtract": ["$$at", {"$floor": "$$at"}]}
    between = {"$multiply": [{"$subtract": [high, low]}, part]}
    return {"$let": {"vars": {"at": at}, "in": {"$add": [low, between]}}}


def pay(fields: Group) -> list[dict[str, Any]]:
    """The lower quarter, the middle and the upper quarter of a year's pay.

    An ad counts with the middle of its range. Estimates stay out. So does pay with one end only
    and pay in another currency than the country's.
    """
    own_currency = [{"country": c, "currency": money} for c, money in CURRENCIES.items()]
    enough = {
        "$and": [
            {"$gte": ["$paid", LEAST_PAID]},
            {"$lte": [{"$multiply": ["$biggest", 2]}, "$paid"]},
        ]
    }
    quarters = {"lower": 0.25, "middle": 0.5, "upper": 0.75}
    return [
        {
            "$match": {
                "$or": own_currency,
                "pay_period": "year",
                "pay_is_estimate": False,
                "pay_min": {"$ne": None},
                "pay_max": {"$ne": None},
            }
        },
        {
            "$group": {
                "_id": {**_key(fields), "company": "$company"},
                "paid": {"$sum": 1},
                "pays": {"$push": {"$avg": ["$pay_min", "$pay_max"]}},
            }
        },
        {
            "$group": {
                "_id": _same_key(fields),
                "paid": {"$sum": "$paid"},
                "biggest": {"$max": "$paid"},
                "pays": {"$push": "$pays"},
            }
        },
        {
            "$set": {
                "pays": {
                    "$sortArray": {
                        "input": {
                            "$reduce": {
                                "input": "$pays",
                                "initialValue": [],
                                "in": {"$concatArrays": ["$$value", "$$this"]},
                            }
                        },
                        "sortBy": 1,
                    }
                }
            }
        },
        {
            "$project": {
                "paid": 1,
                **{
                    name: {"$cond": [enough, _quarter(share), None]}
                    for name, share in quarters.items()
                },
            }
        },
    ]


def skills(fields: Group) -> list[dict[str, Any]]:
    """The skills with the most ads. Ties go by name."""
    return [
        {"$match": {"country": {"$ne": None}}},
        {"$unwind": "$skills"},
        {"$group": {"_id": {**_key(fields), "skill": "$skills"}, "ads": {"$sum": 1}}},
        {"$match": {"ads": {"$gte": LEAST_SKILLED}}},
        {"$sort": {"ads": -1, "_id.skill": 1}},
        {
            "$group": {
                "_id": _same_key(fields),
                "skills": {"$push": {"skill": "$_id.skill", "ads": "$ads"}},
            }
        },
    ]


def adzuna_totals(run_id: str) -> list[dict[str, Any]]:
    """Adzuna's own number of ads in each category. Every page of one states the same total.

    Adding them up gives no country total. Adzuna has many ads outside the swept categories.
    """
    by_category = {"country": "$request.country", "category": "$request.category"}
    return [
        {"$match": {"run": run_id}},
        {"$group": {"_id": by_category, "total": {"$max": "$body.count"}}},
    ]


def newest_sweep(runs: Collection, ads: Collection) -> str | None:
    """The complete sweep that the newest Adzuna ads name.

    A later sweep counts once the clean ads hold it. Runs stored before the source field are
    Adzuna's.
    """
    named = ads.distinct("newest_run", {"source": ADZUNA})
    query = {"_id": {"$in": named}, "state": COMPLETE, "source": {"$in": [ADZUNA, None]}}
    run = runs.find_one(query, sort=[("number", -1)])
    return run["_id"] if run else None


def market(store: RawStore, clean: CleanAds, fields: Group) -> dict[Group, dict[str, Any]]:
    """Every group's numbers under its country or its country and category."""
    pipelines = [(clean.ads, build(fields)) for build in (count_ads, pay, skills)]
    sweep = newest_sweep(store.runs, clean.ads) if fields == CATEGORY else None
    if sweep:
        pipelines.append((store.pages, adzuna_totals(sweep)))
    found: dict[Group, dict[str, Any]] = {}
    for collection, pipeline in pipelines:
        for group in collection.aggregate(pipeline):
            key = group.pop("_id")
            found.setdefault(tuple(key[field] for field in fields), {}).update(group)
    return found

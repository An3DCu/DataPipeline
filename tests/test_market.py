"""The market pipelines on hand-built ads. Every expected number is worked out by hand."""

from datetime import UTC, datetime

import pytest

from datapipeline.analytics.market import CATEGORY, COUNTRY, market, newest_sweep
from datapipeline.show_market import Market

pytestmark = pytest.mark.stores

AT = datetime(2020, 1, 1, tzinfo=UTC)
IT, SALES = ("de", "it-jobs"), ("de", "sales-jobs")


def add(clean_ads, *ads):
    """Inserts ads that state a year's pay of 30,000 to 40,000 unless told otherwise."""
    start = clean_ads.ads.count_documents({})
    base = {
        "source": "adzuna",
        "newest_run": "r0001",
        "country": "de",
        "category": "it-jobs",
        "currency": "EUR",
        "pay_min": 30000.0,
        "pay_max": 40000.0,
        "pay_period": "year",
        "pay_is_estimate": False,
        "skills": [],
    }
    clean_ads.ads.insert_many(
        {"_id": start + n, "company": f"Kantine {start + n}"} | base | one
        for n, one in enumerate(ads)
    )


def pays(group):
    return [group[name] for name in ("lower", "middle", "upper")]


def ranges(*middles):
    """Ads whose ranges have these middles. Each range is 2,000 wide."""
    return [{"pay_min": one - 1000.0, "pay_max": one + 1000.0} for one in middles]


def test_ads_are_counted_per_country_and_category(store, clean_ads):
    add(clean_ads, {}, {}, {"category": "sales-jobs"}, {"country": "at"}, {"country": None})
    counted = {key: group["ads"] for key, group in market(store, clean_ads, COUNTRY).items()}
    assert counted == {("de",): 3, ("at",): 1}
    counted = {key: group["ads"] for key, group in market(store, clean_ads, CATEGORY).items()}
    assert counted == {IT: 2, SALES: 1, ("at", "it-jobs"): 1}


def test_newest_ads_are_counted_apart(store, clean_ads):
    old = {"newest_run": None, "skills": ["SAP"]}
    board = {"newest_run": "r0005", "source": "workingnomads"}
    add(clean_ads, *[old] * 7, {}, {}, board, old | {"category": "sales-jobs"})
    group = market(store, clean_ads, CATEGORY)[IT]
    assert (group["newest"], group["ads"]) == (3, 10)
    # Pay and skills use all ten.
    assert (group["paid"], pays(group)) == (10, [35000, 35000, 35000])
    assert [(one["skill"], one["ads"]) for one in group["skills"]] == [("SAP", 7)]
    assert market(store, clean_ads, CATEGORY)[SALES]["newest"] == 0
    assert market(store, clean_ads, COUNTRY)[("de",)]["newest"] == 3


def test_the_quarters_of_ten_ads(store, clean_ads):
    # The middles run from 20,000 to 38,000 in steps of 2,000. The quarters sit at the
    # places 2.25, 4.5 and 6.75 counted from 0.
    add(clean_ads, *ranges(38000, 20000, 36000, 22000, 34000, 24000, 32000, 26000, 30000, 28000))
    group = market(store, clean_ads, CATEGORY)[IT]
    assert (group["paid"], pays(group)) == (10, [24500, 29000, 33500])


def test_the_quarters_of_eleven_ads(store, clean_ads):
    # The places are 2.5, 5 and 7.5 here.
    add(clean_ads, *ranges(*range(20000, 42000, 2000)))
    assert pays(market(store, clean_ads, CATEGORY)[IT]) == [25000, 30000, 35000]


def test_a_country_takes_all_its_categories(store, clean_ads):
    add(clean_ads, *ranges(*[20000] * 5))
    add(clean_ads, *[one | {"category": "sales-jobs"} for one in ranges(*[40000] * 5)])
    group = market(store, clean_ads, COUNTRY)[("de",)]
    assert (group["paid"], pays(group)) == (10, [20000, 30000, 40000])


def test_nine_ads_are_too_few(store, clean_ads):
    add(clean_ads, *[{}] * 9)
    group = market(store, clean_ads, CATEGORY)[IT]
    assert (group["paid"], pays(group)) == (9, [None, None, None])


def test_no_company_may_state_more_than_half(store, clean_ads):
    big = {"company": "Nordlicht Kantine"}
    add(clean_ads, *[big] * 5, *[{}] * 5)
    assert pays(market(store, clean_ads, CATEGORY)[IT]) == [35000, 35000, 35000]
    add(clean_ads, big)
    group = market(store, clean_ads, CATEGORY)[IT]
    assert (group["paid"], pays(group)) == (11, [None, None, None])


@pytest.mark.parametrize(
    "left_out",
    [
        {"pay_is_estimate": True},
        {"pay_period": None},
        {"pay_period": "month"},
        {"pay_period": "hour"},
        {"pay_min": None},
        {"pay_max": None},
        {"currency": "USD"},
    ],
)
def test_pay_that_does_not_count(store, clean_ads, left_out):
    high = {"pay_min": 90000.0, "pay_max": 90000.0}
    add(clean_ads, *[{}] * 10, high | left_out)
    group = market(store, clean_ads, CATEGORY)[IT]
    assert (group["ads"], group["paid"], pays(group)) == (11, 10, [35000, 35000, 35000])


def test_each_country_counts_in_its_own_currency(store, clean_ads):
    add(clean_ads, *[{"country": "pl", "currency": "PLN"}] * 10)
    assert pays(market(store, clean_ads, COUNTRY)[("pl",)]) == [35000, 35000, 35000]


def test_skills_need_five_ads_and_ties_go_by_name(store, clean_ads):
    add(clean_ads, *[{"skills": ["SAP", "Java"]}] * 5, {"skills": ["Go"]}, {"skills": ["Go"]})
    add(clean_ads, *[{"skills": ["Go", "SQL"]}] * 2, *[{"skills": ["SQL"]}] * 4)
    group = market(store, clean_ads, CATEGORY)[IT]
    assert [(one["skill"], one["ads"]) for one in group["skills"]] == [
        ("SQL", 6),
        ("Java", 5),
        ("SAP", 5),
    ]


def sweep(store, state, *totals, source="adzuna"):
    run = store.start_run(AT, source)
    for country, category, total in totals:
        for page in (1, 2):
            request = {"country": country, "category": category, "page": page}
            store.pages.insert_one({"run": run, "request": request, "body": {"count": total}})
    store.finish_run(run, state, AT)
    return run


def test_adzunas_totals_come_from_the_sweep_of_the_newest_ads(store, clean_ads):
    sweep(store, "complete", ("de", "it-jobs", 1))
    named = sweep(store, "complete", ("de", "it-jobs", 700), ("de", "sales-jobs", 50))
    crawl = sweep(store, "complete", ("de", "it-jobs", 8), source="workingnomads")
    # run clean hasn't run since this one.
    sweep(store, "complete", ("de", "it-jobs", 9))
    add(clean_ads, {"newest_run": named}, {"newest_run": None})
    add(clean_ads, {"newest_run": crawl, "source": "workingnomads"})
    assert newest_sweep(store.runs, clean_ads.ads) == named
    assert "total" not in market(store, clean_ads, COUNTRY)[("de",)]
    by_category = market(store, clean_ads, CATEGORY)
    assert (by_category[IT]["total"], by_category[SALES]) == (700, {"total": 50})


def test_an_unfinished_sweep_gives_no_totals(store, clean_ads):
    run = sweep(store, "partial", ("de", "it-jobs", 9))
    add(clean_ads, {"newest_run": run})
    assert newest_sweep(store.runs, clean_ads.ads) is None
    assert "total" not in market(store, clean_ads, CATEGORY)[IT]


def show(store, clean_ads, country=None):
    lines = []
    return Market(store, clean_ads, out=lines.append).run(country), lines


NEWEST = (
    "Newest counts the ads that the last full sweep or crawl saw. "
    "Ads from documents and scans always count."
)


def test_the_country_table(store, clean_ads):
    add(clean_ads, *[{"skills": ["SAP"]}] * 10, {"country": None})
    done, lines = show(store, clean_ads)
    assert done
    assert lines[:3] == [
        "country  newest    all   paid  currency   lower   middle    upper  top skills",
        "de           10     10     10  EUR       35,000   35,000   35,000  SAP 10",
        "at            0      0      0  EUR            -        -        -  -",
    ]
    assert len(lines) == 1 + 8 + 7
    assert lines[9:] == [
        "",
        NEWEST,
        "Pay is a year's pay from all ads that state both ends.",
        "A dash under pay means under 10 such ads or one company with over half of them.",
        "A skill shows from 5 ads. Older ones count.",
        "A sweep takes 10 pages of IT jobs and 2 of each other category. "
        "Pay per country leans on IT.",
        "1 ad names no single country. It isn't in the table.",
    ]


def test_the_category_table(store, clean_ads):
    skills = ["Java", "Python", "SAP", "SQL"]
    british = {"country": "gb", "currency": "GBP", "skills": skills}
    add(clean_ads, *[british] * 7, *[british | {"newest_run": None}] * 3)
    sweep(store, "complete", ("gb", "it-jobs", 1234567))
    done, lines = show(store, clean_ads, "gb")
    assert done
    header = (
        "category                       on Adzuna  newest    all   paid   lower   middle    upper"
    )
    row = "it-jobs                        1,234,567       7     10     10  35,000   35,000   35,000"
    assert lines[0] == f"{header}  top skills"
    assert f"{row}  Java 10, Python 10, SAP 10" in lines
    assert len(lines) == 1 + 27 + 6
    assert lines[-5] == NEWEST
    assert lines[-4] == "Pay is a year's pay in GBP from all ads that state both ends."
    assert lines[-1] == (
        "On Adzuna is Adzuna's own total for the category in the sweep that newest counts."
    )


def test_no_clean_ads_yet(store, clean_ads):
    line = "There are no clean ads yet. Run datapipeline run clean first."
    assert show(store, clean_ads) == (False, [line])


def test_clean_ads_from_an_older_version(store, clean_ads):
    clean_ads.ads.insert_one({"_id": "adzuna:1", "country": "de"})
    line = "clean.ads was built by an older version. Run datapipeline run clean again."
    assert show(store, clean_ads) == (False, [line])

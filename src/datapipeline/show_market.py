"""The market stage. It prints the numbers of every country or of one country's categories."""

from collections.abc import Callable
from typing import Any

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.analytics.market import CATEGORY, COUNTRY, LEAST_PAID, LEAST_SKILLED, market
from datapipeline.collect import plural
from datapipeline.config import CATEGORIES, COUNTRIES, CURRENCIES, IT_PAGES, PAGES
from datapipeline.raw.mongo import RawStore

TOP_SKILLS = 3
CATEGORY_WIDTH = max(len(category) for category in CATEGORIES)

COUNTS = f"{'newest':>8}{'all':>7}{'paid':>7}"
QUARTERS = f"{'lower':>8}{'middle':>9}{'upper':>9}"
COUNTRY_HEADER = f"{'country':<7}{COUNTS}  {'currency':<8}{QUARTERS}  top skills"
CATEGORY_HEADER = f"{'category':<{CATEGORY_WIDTH}}{'on Adzuna':>11}{COUNTS}{QUARTERS}  top skills"


def whole(value: float | None) -> str:
    return "-" if value is None else f"{value:,.0f}"


def counts(group: dict[str, Any]) -> str:
    newest, every, paid = (group.get(name, 0) for name in ("newest", "ads", "paid"))
    return f"{newest:>8,}{every:>7,}{paid:>7,}"


def quarters(group: dict[str, Any]) -> str:
    lower, middle, upper = (whole(group.get(name)) for name in ("lower", "middle", "upper"))
    return f"{lower:>8}{middle:>9}{upper:>9}"


def top_skills(group: dict[str, Any]) -> str:
    found = group.get("skills", [])[:TOP_SKILLS]
    return ", ".join(f"{one['skill']} {one['ads']}" for one in found) or "-"


class Market:
    def __init__(
        self, store: RawStore, clean: CleanAds, *, out: Callable[[str], None] = print
    ) -> None:
        self.store = store
        self.clean = clean
        self.out = out

    def run(self, country: str | None = None) -> bool:
        """False when there are no clean ads or when an older version built them."""
        ad = self.clean.ads.find_one()
        if ad is None:
            self.out("There are no clean ads yet. Run datapipeline run clean first.")
            return False
        if "newest_run" not in ad:
            self.out("clean.ads was built by an older version. Run datapipeline run clean again.")
            return False
        if country is None:
            self._countries()
        else:
            self._categories(country)
        return True

    def _countries(self) -> None:
        groups = market(self.store, self.clean, COUNTRY)
        self.out(COUNTRY_HEADER)
        for code in COUNTRIES:
            group = groups.get((code,), {})
            money = f"  {CURRENCIES[code]:<8}"
            row = f"{code:<7}{counts(group)}{money}{quarters(group)}  {top_skills(group)}"
            self.out(row)
        self._notes("a year's pay")
        self.out(
            f"A sweep takes {IT_PAGES} pages of IT jobs and {PAGES} of each other category. "
            "Pay per country leans on IT."
        )
        nowhere = self.clean.ads.count_documents({"country": None})
        if nowhere:
            verb, table = ("names", "It isn't") if nowhere == 1 else ("name", "They aren't")
            ads = plural(nowhere, "ad", "ads")
            self.out(f"{ads} {verb} no single country. {table} in the table.")

    def _categories(self, country: str) -> None:
        groups = market(self.store, self.clean, CATEGORY)
        self.out(CATEGORY_HEADER)
        for category in CATEGORIES:
            group = groups.get((country, category), {})
            name = f"{category:<{CATEGORY_WIDTH}}"
            total = whole(group.get("total"))
            self.out(f"{name}{total:>11}{counts(group)}{quarters(group)}  {top_skills(group)}")
        self._notes(f"a year's pay in {CURRENCIES[country]}")
        self.out(
            "On Adzuna is Adzuna's own total for the category in the sweep that newest counts."
        )

    def _notes(self, pay: str) -> None:
        self.out("")
        self.out(
            "Newest counts the ads that the last full sweep or crawl saw. "
            "Ads from documents and scans always count."
        )
        self.out(f"Pay is {pay} from all ads that state both ends.")
        self.out(
            f"A dash under pay means under {LEAST_PAID} such ads "
            "or one company with over half of them."
        )
        self.out(f"A skill shows from {LEAST_SKILLED} ads. Older ones count.")

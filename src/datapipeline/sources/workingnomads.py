"""The Working Nomads job board. Its listing needs a browser. Each job page is plain HTML."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from datapipeline.config import COUNTRY_NAMES
from datapipeline.schema import AD_FIELDS

SOURCE = "workingnomads"
SITE = "https://www.workingnomads.com"
HOST = "www.workingnomads.com"
LISTING_PATH = "/jobs"
SNIPPET_LENGTH = 500

# An on-site job page ends in the job's id. Links to /job/go/ lead to employers' sites.
_JOB_PATH = re.compile(r"^/jobs/[a-z0-9-]+-(\d+)/?$")

CONTRACT_TIMES = {"FULL_TIME": "full_time", "PART_TIME": "part_time"}
CONTRACT_TYPES = {"CONTRACTOR": "contract"}
SALARY_PERIODS = {"YEAR": "year", "MONTH": "month", "HOUR": "hour"}

# A job page lists a few facts in rows under its title. Each row has an icon of its own.
PLACE_ICON = "fa-map-marker"
CONTRACT_ICON = "fa-clock-o"
POSTED_ICON = "fa-calendar"

# The words in a page's contract row and the block's word for the same contract.
CONTRACT_ROWS = {
    "Full-time": "FULL_TIME",
    "Part-time": "PART_TIME",
    "Freelance / Contract": "CONTRACTOR",
}

BLOCK = "block"
HTML = "html"

_PAGE_TITLE = re.compile(r"\[Remote Job\] (.+) \| Working Nomads")
# A row in weeks or months is too rough to give a date.
_POSTED = re.compile(r"Posted (\d+) (minute|hour|day)s? ago")


@dataclass(frozen=True)
class Reading:
    """What one job page gave. `estimated` names the fields that were worked out."""

    fields: dict[str, Any]
    read_from: str
    estimated: tuple[str, ...] = ()

    def trail_fields(self) -> dict[str, Any]:
        """What the ad's trail keeps about this reading."""
        read: dict[str, Any] = {"read_from": self.read_from}
        return read | ({"estimated": list(self.estimated)} if self.estimated else {})

    def fill_only(self) -> tuple[str, ...]:
        """A date worked out from the page only fills an empty one."""
        return ("posted_at",) if self.read_from == HTML else ()


def job_id(path: str) -> str | None:
    """The job's id from an on-site job page path. None for any other path."""
    match = _JOB_PATH.match(path)
    return match.group(1) if match else None


def job_links(html: str) -> list[str]:
    """The on-site job pages a listing links to. Each comes once. They keep the listing's order."""
    soup = BeautifulSoup(html, "lxml")
    links: list[str] = []
    for anchor in soup.find_all("a", href=True):
        url = urlparse(urljoin(SITE, anchor["href"]))
        if url.netloc != HOST or job_id(url.path) is None:
            continue
        path = url.path.rstrip("/")
        if path not in links:
            links.append(path)
    return links


def find_posting(html: str) -> dict[str, Any] | None:
    """The page's schema.org JobPosting block. None when the page has none."""
    soup = BeautifulSoup(html, "lxml")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


def plain_text(html: str) -> str:
    """Text without tags. Runs of spaces and line breaks become one space.

    A space that tags left before a punctuation mark goes too.
    """
    return _one_line(BeautifulSoup(html, "lxml").get_text(" "))


def _one_line(text: str) -> str:
    return re.sub(r" ([.,;:!?])", r"\1", _spaced(text))


def _spaced(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _row(soup: BeautifulSoup, icon: str) -> str | None:
    """The text of the row with this icon. None when the page has no such row."""
    # A page has the rows twice. The sidebar's copy cuts a long list of places short.
    rows = soup.select_one(".jd-mobile-meta .jd-meta-lines") or soup.find(class_="jd-meta-lines")
    mark = rows.find(class_=icon) if rows else None
    row = mark.find_parent(class_="jd-meta-line") if mark else None
    if row is None:
        return None
    # A long list of places is folded. Its button isn't part of the place.
    place = row.find(class_="jd-loc__text") or row
    return _one_line(place.get_text(" ")) or None


def _country(place: str | None) -> str | None:
    """The code of the one country a place names. None for any other place."""
    return COUNTRY_NAMES.get((place or "").casefold())


def _regions(posting: dict[str, Any]) -> str | None:
    """Every region the block names."""
    named = posting.get("applicantLocationRequirements")
    named = named if isinstance(named, list) else [named]
    return ", ".join(r["name"] for r in named if isinstance(r, dict) and r.get("name")) or None


def _posted_at(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    # MongoDB keeps milliseconds. A finer time would look changed at the next sighting.
    return parsed.astimezone(UTC).replace(microsecond=parsed.microsecond // 1000 * 1000)


def _amount(value: Any) -> float | None:
    try:
        return float(value)
    except TypeError, ValueError:
        return None


def _pay(posting: dict[str, Any]) -> dict[str, Any]:
    """The pay a block states. Pay without a currency is left out."""
    salary = posting.get("baseSalary")
    value = salary.get("value") if isinstance(salary, dict) else None
    if not isinstance(value, dict) or not salary.get("currency"):
        return {}
    low, high = _amount(value.get("minValue")), _amount(value.get("maxValue"))
    if low is None and high is None:
        return {}
    return {
        "salary_min": low,
        "salary_max": high,
        "currency": salary["currency"],
        "salary_is_estimate": False,
        "salary_period": SALARY_PERIODS.get(value.get("unitText")),
    }


def ad_from_posting(posting: dict[str, Any], path: str, place: str | None = None) -> dict[str, Any]:
    """Builds the ad's fields from a page's JobPosting block.

    `place` is the page's own row. The block's regions stand in when the page has none.
    """
    place = place or _regions(posting)
    company = posting.get("hiringOrganization") or {}
    description = posting.get("description") or ""
    employment = posting.get("employmentType")
    ad = {
        "source": SOURCE,
        "source_id": job_id(path),
        "country": _country(place),
        "category": posting.get("industry"),
        "title": posting.get("title"),
        "company": company.get("name") if isinstance(company, dict) else None,
        "location": place,
        "snippet": plain_text(description)[:SNIPPET_LENGTH] or None,
        "contract_time": CONTRACT_TIMES.get(employment),
        "contract_type": CONTRACT_TYPES.get(employment),
        "posted_at": _posted_at(posting.get("datePosted")),
        "url": SITE + path,
        **_pay(posting),
    }
    return {field: ad.get(field) for field in AD_FIELDS}


def _estimated_date(posted: str | None, fetched_at: datetime) -> datetime | None:
    """Counts back from the fetch. "Posted 5 hours ago" is exact to the hour."""
    match = _POSTED.fullmatch(posted or "")
    if match is None:
        return None
    ago = timedelta(**{f"{match.group(2)}s": int(match.group(1))})
    return (fetched_at - ago).replace(microsecond=0)


def _ad_from_html(soup: BeautifulSoup, path: str, fetched_at: datetime) -> dict[str, Any] | None:
    """Builds the ad's fields from the page itself. None when it names no title or company."""
    heading, meta = soup.find("h1"), soup.find("meta", property="og:title")
    named = _PAGE_TITLE.fullmatch(_spaced(meta.get("content", ""))) if meta else None
    title = _spaced(heading.get_text(" ")) if heading else ""
    if not title or named is None or not named.group(1).startswith(f"{title} at "):
        return None
    crumbs = [link.get_text(" ", strip=True) for link in soup.select("nav.jd-breadcrumb a")]
    description = soup.find(class_="jd-description")
    snippet = _one_line(description.get_text(" ")) if description else ""
    place = _row(soup, PLACE_ICON)
    contract = CONTRACT_ROWS.get(_row(soup, CONTRACT_ICON) or "", "")
    ad = {
        "source": SOURCE,
        "source_id": job_id(path),
        "country": _country(place),
        "category": crumbs[-1] if crumbs else None,
        "title": title,
        "company": named.group(1).removeprefix(f"{title} at ") or None,
        "location": place,
        "snippet": snippet[:SNIPPET_LENGTH] or None,
        "contract_time": CONTRACT_TIMES.get(contract),
        "contract_type": CONTRACT_TYPES.get(contract),
        "posted_at": _estimated_date(_row(soup, POSTED_ICON), fetched_at),
        "url": SITE + path,
    }
    return {field: ad.get(field) for field in AD_FIELDS}


def read_job_page(html: str, path: str, fetched_at: datetime) -> Reading | None:
    """Reads a job page's block. A page without one is read from its HTML.

    None means the page gives no ad.
    """
    soup = BeautifulSoup(html, "lxml")
    posting = find_posting(html)
    if posting is not None:
        return Reading(ad_from_posting(posting, path, _row(soup, PLACE_ICON)), BLOCK)
    fields = _ad_from_html(soup, path, fetched_at)
    if fields is None:
        return None
    return Reading(fields, HTML, ("posted_at",) if fields["posted_at"] else ())


class BrowserFailed(Exception):
    """Edge couldn't be started or couldn't load the listing."""


def render_listing(
    user_agent: str,
    limit: int,
    max_clicks: int,
    pace: float,
    sleep: Callable[[float], None],
) -> tuple[str, int]:
    """Opens the listing in Edge without a window and clicks Show more.

    It stops at `limit` job links. It also stops after a click that adds no new link
    and after `max_clicks` clicks.
    Returns the rendered HTML and the number of clicks.
    """
    from selenium import webdriver
    from selenium.common.exceptions import WebDriverException
    from selenium.webdriver.common.by import By
    from selenium.webdriver.edge.options import Options

    options = Options()
    options.add_argument("--headless=new")
    options.add_argument(f"--user-agent={user_agent}")
    try:
        driver = webdriver.Edge(options=options)
    except WebDriverException:
        raise BrowserFailed("start") from None
    try:
        driver.set_page_load_timeout(60)
        driver.get(SITE + LISTING_PATH)
        count = _wait_for_more(driver, 0, pace, sleep)
        clicks = 0
        show_more = (
            "//*[self::button or self::a][contains(translate(normalize-space(.),"
            " 'SHOWMORE', 'showmore'), 'show more')]"
        )
        while count < limit and clicks < max_clicks:
            buttons = driver.find_elements(By.XPATH, show_more)
            if not buttons:
                break
            sleep(pace)
            driver.execute_script("arguments[0].click();", buttons[0])
            clicks += 1
            grown = _wait_for_more(driver, count, pace, sleep)
            if grown <= count:
                break
            count = grown
        return driver.page_source, clicks
    except WebDriverException:
        raise BrowserFailed("listing") from None
    finally:
        driver.quit()


def _wait_for_more(driver: Any, count: int, pace: float, sleep: Callable[[float], None]) -> int:
    """Waits up to 3 paces for the listing to hold more than `count` job links."""
    found = count
    for _ in range(3):
        sleep(pace)
        found = len(job_links(driver.page_source))
        if found > count:
            break
    return found

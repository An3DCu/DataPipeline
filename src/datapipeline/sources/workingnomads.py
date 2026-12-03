"""Working Nomads, the job board. Its listing needs a browser. Each job page is plain HTML."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from datapipeline.schema import AD_FIELDS

SOURCE = "workingnomads"
SITE = "https://www.workingnomads.com"
HOST = "www.workingnomads.com"
LISTING_PATH = "/jobs"
SNIPPET_LENGTH = 500

# An on-site job page ends in the job's id. Links to /job/go/ lead to employers' sites.
_JOB_PATH = re.compile(r"^/jobs/[a-z0-9-]+-(\d+)/?$")

# A region that names one of the 8 countries gets its code. The whole text has to match.
COUNTRY_NAMES = {
    "germany": "de",
    "deutschland": "de",
    "austria": "at",
    "netherlands": "nl",
    "the netherlands": "nl",
    "united kingdom": "gb",
    "uk": "gb",
    "great britain": "gb",
    "france": "fr",
    "poland": "pl",
    "italy": "it",
    "united states": "us",
    "usa": "us",
    "us": "us",
}

CONTRACT_TIMES = {"FULL_TIME": "full_time", "PART_TIME": "part_time"}
CONTRACT_TYPES = {"CONTRACTOR": "contract"}


def job_id(path: str) -> str | None:
    """The job's id from an on-site job page path. None for any other path."""
    match = _JOB_PATH.match(path)
    return match.group(1) if match else None


def job_links(html: str) -> list[str]:
    """The on-site job pages a listing links to. Each comes once, in the listing's order."""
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
    text = BeautifulSoup(html, "lxml").get_text(" ")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r" ([.,;:!?])", r"\1", text)


def _region(posting: dict[str, Any]) -> str | None:
    requirement = posting.get("applicantLocationRequirements")
    if isinstance(requirement, list):
        requirement = requirement[0] if requirement else None
    if isinstance(requirement, dict):
        return requirement.get("name") or None
    return None


def _posted_at(value: Any) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def ad_from_posting(posting: dict[str, Any], path: str) -> dict[str, Any]:
    """Builds the ad's 19 fields from a page's JobPosting block. The board has no pay."""
    region = _region(posting)
    company = posting.get("hiringOrganization") or {}
    description = posting.get("description") or ""
    employment = posting.get("employmentType")
    ad = {
        "source": SOURCE,
        "source_id": job_id(path),
        "country": COUNTRY_NAMES.get((region or "").strip().lower()),
        "category": posting.get("industry"),
        "title": posting.get("title"),
        "company": company.get("name") if isinstance(company, dict) else None,
        "location": region,
        "snippet": plain_text(description)[:SNIPPET_LENGTH] or None,
        "contract_time": CONTRACT_TIMES.get(employment),
        "contract_type": CONTRACT_TYPES.get(employment),
        "posted_at": _posted_at(posting.get("datePosted")),
        "url": SITE + path,
    }
    return {field: ad.get(field) for field in AD_FIELDS}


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

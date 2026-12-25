"""One crawl of the job board into the raw store. The scraper also prints the summary."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import requests

from datapipeline.collect import plural, wait_before_retry
from datapipeline.config import SCRAPER_NAME, SCRAPER_USER_AGENT
from datapipeline.raw.mongo import RawStore
from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.sources import robots, workingnomads
from datapipeline.sources.workingnomads import BrowserFailed

PACE_SECONDS = 5.0
LIMIT = 200
MAX_CLICKS = 20
TRIES = 5
TIMEOUT_SECONDS = 30

HEADER = f"{'pages':>5}{'ads':>7}{'new':>7}{'seen again':>12}{'skipped':>9}"


@dataclass
class Tally:
    pages: int = 0
    ads: int = 0
    new: int = 0
    seen_again: int = 0
    robots_skipped: int = 0
    gone: int = 0
    from_html: int = 0
    no_ad: int = 0

    @property
    def skipped(self) -> int:
        return self.robots_skipped + self.gone


def table_row(tally: Tally) -> str:
    return (
        f"{tally.pages:>5,}{tally.ads:>7,}{tally.new:>7,}{tally.seen_again:>12,}{tally.skipped:>9,}"
    )


def end_words(tally: Tally) -> str:
    """The counts a complete crawl names. Each kind is left out when it's zero."""
    words = ["The batch is complete."]
    if tally.robots_skipped:
        counted = plural(tally.robots_skipped, "page was", "pages were")
        words.append(f"{counted} skipped by robots.txt.")
    if tally.gone:
        words.append(f"{plural(tally.gone, 'job was', 'jobs were')} gone.")
    if tally.from_html:
        were = "was" if tally.from_html == 1 else "were"
        words.append(f"{plural(tally.from_html, 'ad', 'ads')} {were} read from the page's HTML.")
    if tally.no_ad:
        words.append(f"{plural(tally.no_ad, 'page', 'pages')} gave no ad.")
    return " ".join(words)


def robots_stop_words(fetch: robots.RobotsFetch) -> str:
    """Why a crawl can't start. The reason comes first."""
    where = f"robots.txt on {workingnomads.HOST}"
    if fetch.stop == "status":
        return f"{where} answered {fetch.status}. Nothing was crawled."
    if fetch.stop == "redirects":
        return f"{where} redirected more than {robots.MAX_REDIRECTS} times. Nothing was crawled."
    return f"{where} couldn't be reached. Nothing was crawled."


class Stop(Exception):
    """Ends a crawl early. The message is the reason the summary prints."""


class Scraper:
    def __init__(
        self,
        store: RawStore,
        *,
        session: Any = None,
        render: Callable[..., tuple[str, int]] = workingnomads.render_listing,
        out: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] | None = None,
        limit: int = LIMIT,
    ) -> None:
        self.store = store
        self.session = session or requests.Session()
        self.render = render
        self.out = out
        self.sleep = sleep
        self.now = now or (lambda: datetime.now(UTC))
        self.limit = limit

    def run(self) -> str | None:
        """Crawls the newest jobs. Returns the run's state. None means nothing was crawled."""
        fetched = robots.fetch(workingnomads.SITE, SCRAPER_USER_AGENT, SCRAPER_NAME, self.session)
        if fetched.policy is None:
            self.store.save_robots(
                None, workingnomads.SITE, fetched.url, fetched.status, fetched.body, self.now()
            )
            self.out(robots_stop_words(fetched))
            return None
        policy = fetched.policy
        if not policy.allows(workingnomads.LISTING_PATH):
            self.store.save_robots(
                None, workingnomads.SITE, fetched.url, fetched.status, fetched.body, self.now()
            )
            self.out(
                f"robots.txt on {workingnomads.HOST} disallows {workingnomads.LISTING_PATH}. "
                "Nothing was crawled."
            )
            return None
        pace = robots.pace_seconds(policy, PACE_SECONDS)

        try:
            html, clicks = self.render(SCRAPER_USER_AGENT, self.limit, MAX_CLICKS, pace, self.sleep)
        except BrowserFailed as failure:
            if str(failure) == "start":
                self.out("Edge couldn't be started for Selenium. Nothing was crawled.")
            else:
                self.out(
                    f"Edge couldn't load {workingnomads.HOST}{workingnomads.LISTING_PATH}. "
                    "Nothing was crawled."
                )
            return None

        run_id = self.store.start_run(self.now(), workingnomads.SOURCE)
        self.store.save_robots(
            run_id, workingnomads.SITE, fetched.url, fetched.status, fetched.body, self.now()
        )
        links = workingnomads.job_links(html)[: self.limit]
        listing_id, _ = self.store.save_html_page(
            run_id,
            workingnomads.SOURCE,
            "listing",
            {"url": workingnomads.SITE + workingnomads.LISTING_PATH},
            html.encode("utf-8"),
            self.now(),
            {"clicks": clicks, "links": len(links)},
        )

        self.out(
            f"Scraping run {run_id}: {workingnomads.HOST.removeprefix('www.')}, "
            f"the newest {self.limit} jobs."
        )
        self.out(f"robots.txt allows the crawl. One request every {pace:g} seconds.")
        self.out(
            f"The listing gave {plural(len(links), 'job link', 'job links')} "
            f"after {plural(clicks, 'click', 'clicks')}."
        )
        self.out("")
        self.out(HEADER)

        tally = Tally()
        current = links[0] if links else workingnomads.LISTING_PATH
        try:
            for path in links:
                current = path
                if not policy.allows(path):
                    tally.robots_skipped += 1
                    continue
                self._collect_job(run_id, listing_id, path, pace, tally)
        except (Stop, KeyboardInterrupt) as stop:
            reason = "It was stopped by hand." if isinstance(stop, KeyboardInterrupt) else str(stop)
            self.out(table_row(tally))
            self.out("")
            self.store.finish_run(run_id, PARTIAL, self.now(), stopped_at={"url": current})
            self.out(f"The batch is partial. It stopped at {current}.")
            self.out(reason)
            self.out("The next run scrape starts a fresh crawl.")
            return PARTIAL

        self.out(table_row(tally))
        self.out("")
        self.store.finish_run(run_id, COMPLETE, self.now())
        self.out(end_words(tally))
        return COMPLETE

    def _collect_job(
        self, run_id: str, listing_id: Any, path: str, pace: float, tally: Tally
    ) -> None:
        response = self._fetch(path, pace)
        if response is None:
            tally.gone += 1
            return
        request = {"url": workingnomads.SITE + path, "listing": listing_id}
        at = self.now()
        page_id, sha = self.store.save_html_page(
            run_id, workingnomads.SOURCE, "job", request, response.content, at
        )
        tally.pages += 1
        html = response.content.decode("utf-8", errors="replace")
        reading = workingnomads.read_job_page(html, path, at)
        if reading is None:
            tally.no_ad += 1
            return
        from_html = reading.read_from == workingnomads.HTML
        read = {"read_from": reading.read_from}
        if reading.estimated:
            read["estimated"] = list(reading.estimated)
        # A date worked out from the page only fills an empty one.
        fill_only = ("posted_at",) if from_html else ()
        outcome = self.store.record_ad(
            run_id, page_id, sha, request, reading.fields, at, read=read, fill_only=fill_only
        )
        tally.ads += 1
        tally.from_html += from_html
        if outcome == "new":
            tally.new += 1
        else:
            tally.seen_again += 1

    def _fetch(self, path: str, pace: float) -> Any:
        """One job page. It's tried up to five times. None means the job is gone or moved away."""
        last_status: int | None = None
        retry_after: float | None = None
        for tries_made in range(TRIES):
            self.sleep(wait_before_retry(tries_made, retry_after) if tries_made else pace)
            try:
                response = self.session.get(
                    workingnomads.SITE + path,
                    headers={"User-Agent": SCRAPER_USER_AGENT},
                    timeout=TIMEOUT_SECONDS,
                    allow_redirects=False,
                )
            except requests.RequestException:
                last_status, retry_after = None, None
                continue
            status = response.status_code
            if status == 200:
                return response
            # A gone job is skipped. A page that sends the crawler elsewhere is skipped too.
            if status in (404, 410) or 300 <= status < 400:
                return None
            last_status = status
            retry_after = _retry_after(response)
            if status == 429 or status >= 500:
                continue
            raise Stop(f"{workingnomads.HOST.removeprefix('www.')} answered {status}.")
        site = workingnomads.HOST.removeprefix("www.")
        if last_status == 429:
            raise Stop(f"{site} answered 429 five times.")
        raise Stop(f"{site} didn't answer after five tries.")


def _retry_after(response: Any) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None or not value.strip().isdigit():
        return None
    return float(value.strip())

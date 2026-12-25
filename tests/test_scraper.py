"""The scraper against the Compose MongoDB. A made-up site and browser answer.

`uv run pytest -m stores` runs these tests. None of them opens a browser or reaches the site.
"""

import io
import json
from datetime import UTC, datetime

import pytest

from datapipeline.runs import COMPLETE, PARTIAL
from datapipeline.scrape import Scraper
from datapipeline.sources.workingnomads import BrowserFailed

pytestmark = pytest.mark.stores

NOW = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
AGENT = "DataPipeline/0.3 (+https://github.com/An3DCu/DataPipeline)"
OPEN_ROBOTS = b"User-agent: *\nDisallow:\n"


def job_page(title, region="Germany"):
    block = {
        "@type": "JobPosting",
        "title": title,
        "datePosted": "2026-11-27T09:46:53+00:00",
        "description": f"<p>{title} wanted.</p>",
        "employmentType": "FULL_TIME",
        "industry": "Development",
        "hiringOrganization": {"@type": "Organization", "name": "Acme Remote"},
        "applicantLocationRequirements": {"@type": "Country", "name": region},
    }
    script = f'<script type="application/ld+json">{json.dumps(block)}</script>'
    return f"<html><head>{script}</head><body><h1>{title}</h1></body></html>".encode()


def bare_page(title, posted):
    """A job page with no JobPosting block."""
    return f"""<html><head>
<meta property="og:title" content="[Remote Job] {title} at Acme Remote | Working Nomads">
</head><body><h1>{title}</h1><div class="jd-meta-lines">
<div class="jd-meta-line"><i class="fa fa-map-marker"></i>Germany</div>
<div class="jd-meta-line"><i class="fa fa-calendar"></i>{posted}</div></div>
<a href="/job/go/2000001/">Apply</a></body></html>""".encode()


def listing(*paths):
    links = "".join(f'<a href="{path}">job</a>' for path in paths)
    return f"<html><body>{links}<a href='/job/go/9/'>apply</a></body></html>"


class Answer:
    def __init__(self, status, body=b"", headers=None):
        self.status_code = status
        self.content = body
        self.headers = headers or {}
        self.raw = io.BytesIO(body)
        self.raw.read = lambda amount, decode_content=False: io.BytesIO.read(self.raw, amount)


class FakeSite:
    """Answers robots.txt and job pages from a table. It remembers every request."""

    def __init__(self, robots=None, pages=None):
        self.robots = robots or Answer(200, OPEN_ROBOTS)
        self.pages = {path: list(answers) for path, answers in (pages or {}).items()}
        self.asked = []

    def get(self, url, headers, timeout, allow_redirects=True, stream=False):
        self.asked.append((url, headers["User-Agent"], allow_redirects))
        if url.endswith("/robots.txt"):
            return self.robots
        path = url.removeprefix("https://www.workingnomads.com")
        answer = self.pages[path].pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def browser(html, clicks=5, fail=None):
    asked = []

    def render(user_agent, limit, max_clicks, pace, sleep):
        asked.append((user_agent, limit, max_clicks, pace))
        if fail:
            raise BrowserFailed(fail)
        return html, clicks

    render.asked = asked
    return render


def scraper(store, site, render, limit=200):
    lines, sleeps = [], []
    machine = Scraper(
        store,
        session=site,
        render=render,
        out=lines.append,
        sleep=sleeps.append,
        now=lambda: NOW,
        limit=limit,
    )
    return machine, lines, sleeps


A = "/jobs/data-engineer-acme-2000001"
B = "/jobs/sales-lead-acme-2000002"
C = "/jobs/old-job-acme-2000003"


def test_a_complete_crawl_keeps_robots_the_listing_and_each_page(store):
    site = FakeSite(
        pages={
            A: [Answer(200, job_page("Data Engineer"))],
            B: [Answer(404)],
            C: [Answer(200, b"<html><body>No block here</body></html>")],
        }
    )
    render = browser(listing(A, B, C), clicks=2)
    machine, lines, sleeps = scraper(store, site, render)
    assert machine.run() == COMPLETE
    assert lines == [
        "Scraping run r0001: workingnomads.com, the newest 200 jobs.",
        "robots.txt allows the crawl. One request every 5 seconds.",
        "The listing gave 3 job links after 2 clicks.",
        "",
        "pages    ads    new  seen again  skipped",
        "    2      1      1           0        1",
        "",
        "The batch is complete. 1 job was gone. 1 page gave no ad.",
    ]
    assert sleeps == [5.0, 5.0, 5.0]
    assert render.asked == [(AGENT, 200, 20, 5.0)]
    assert all(agent == AGENT and redirects is False for _, agent, redirects in site.asked[1:])

    run = store.runs.find_one({"_id": "r0001"})
    assert (run["source"], run["state"]) == ("workingnomads", COMPLETE)
    robots = store.robots.find_one()
    assert (robots["run"], robots["status"], robots["body"]) == ("r0001", 200, OPEN_ROBOTS.decode())
    kinds = sorted(page["kind"] for page in store.pages.find())
    assert kinds == ["job", "job", "listing"]
    listing_page = store.pages.find_one({"kind": "listing"})
    assert (listing_page["clicks"], listing_page["links"]) == (2, 3)

    ad = store.ads.find_one({"_id": "workingnomads:2000001"})
    assert (ad["title"], ad["country"], ad["trail"]["source"]) == (
        "Data Engineer",
        "de",
        "workingnomads",
    )
    first = ad["trail"]["sightings"][0]
    assert first["request"] == {
        "url": "https://www.workingnomads.com" + A,
        "listing": listing_page["_id"],
    }


def test_a_page_robots_disallows_is_skipped_and_counted(store):
    site = FakeSite(
        robots=Answer(200, b"User-agent: *\nDisallow: /jobs/sales-\n"),
        pages={A: [Answer(200, job_page("Data Engineer"))]},
    )
    machine, lines, _ = scraper(store, site, browser(listing(A, B)))
    assert machine.run() == COMPLETE
    assert [url for url, _, _ in site.asked] == [
        "https://www.workingnomads.com/robots.txt",
        "https://www.workingnomads.com" + A,
    ]
    assert lines[-3] == "    1      1      1           0        1"
    assert lines[-1] == "The batch is complete. 1 page was skipped by robots.txt."


def test_a_longer_crawl_delay_sets_the_pace(store):
    site = FakeSite(
        robots=Answer(200, b"User-agent: *\nCrawl-delay: 10\n"),
        pages={A: [Answer(200, job_page("Data Engineer"))]},
    )
    render = browser(listing(A))
    machine, lines, sleeps = scraper(store, site, render)
    assert machine.run() == COMPLETE
    assert lines[1] == "robots.txt allows the crawl. One request every 10 seconds."
    assert sleeps == [10.0]
    assert render.asked[0][3] == 10.0


@pytest.mark.parametrize(
    ("robots", "words"),
    [
        (Answer(503), "robots.txt on www.workingnomads.com answered 503. Nothing was crawled."),
        (
            Answer(200, b"User-agent: *\nDisallow: /jobs\n"),
            "robots.txt on www.workingnomads.com disallows /jobs. Nothing was crawled.",
        ),
    ],
)
def test_robots_that_stop_the_crawl_say_why_first(store, robots, words):
    render = browser(listing(A))
    machine, lines, _ = scraper(store, FakeSite(robots=robots), render)
    assert machine.run() is None
    assert lines == [words]
    assert render.asked == []
    assert store.runs.count_documents({}) == 0
    assert store.robots.find_one()["run"] is None


def test_robots_out_of_reach_stop_the_crawl(store):
    site = FakeSite()

    def get(url, headers, timeout, allow_redirects=True, stream=False):
        import requests

        raise requests.ConnectionError("down")

    site.get = get
    machine, lines, _ = scraper(store, site, browser(listing(A)))
    assert machine.run() is None
    assert lines == [
        "robots.txt on www.workingnomads.com couldn't be reached. Nothing was crawled."
    ]


def test_edge_that_will_not_start_stops_the_crawl(store):
    machine, lines, _ = scraper(store, FakeSite(), browser("", fail="start"))
    assert machine.run() is None
    assert lines == ["Edge couldn't be started for Selenium. Nothing was crawled."]
    assert store.runs.count_documents({}) == 0


def test_five_429s_leave_a_partial_batch(store):
    site = FakeSite(pages={A: [Answer(429)] * 5})
    machine, lines, sleeps = scraper(store, site, browser(listing(A, B)))
    assert machine.run() == PARTIAL
    assert sleeps == [5.0, 5, 10, 20, 40]
    assert lines[-5:] == [
        "    0      0      0           0        0",
        "",
        f"The batch is partial. It stopped at {A}.",
        "workingnomads.com answered 429 five times.",
        "The next run scrape starts a fresh crawl.",
    ]
    run = store.runs.find_one({"_id": "r0001"})
    assert (run["state"], run["stopped_at"]) == (PARTIAL, {"url": A})


def test_a_redirect_is_never_followed(store):
    site = FakeSite(pages={A: [Answer(301, headers={"Location": "https://employer.example/"})]})
    machine, lines, _ = scraper(store, site, browser(listing(A)))
    assert machine.run() == COMPLETE
    assert site.asked[-1][2] is False
    assert lines[-1] == "The batch is complete. 1 job was gone."
    assert store.pages.count_documents({"kind": "job"}) == 0


def test_a_job_from_an_earlier_crawl_is_seen_again(store):
    first = FakeSite(pages={A: [Answer(200, job_page("Data Engineer"))]})
    scraper(store, first, browser(listing(A)))[0].run()
    again = FakeSite(pages={A: [Answer(200, job_page("Senior Data Engineer"))]})
    machine, lines, _ = scraper(store, again, browser(listing(A)))
    assert machine.run() == COMPLETE
    assert lines[0] == "Scraping run r0002: workingnomads.com, the newest 200 jobs."
    assert lines[5] == "    1      1      0           1        0"
    ad = store.ads.find_one({"_id": "workingnomads:2000001"})
    assert (ad["title"], ad["times_seen"]) == ("Senior Data Engineer", 2)
    assert ad["trail"]["sightings"][1]["changed"] == {
        "title": "Data Engineer",
        "snippet": "Data Engineer wanted.",
    }


def test_run_collect_never_resumes_a_scrape_run(store):
    site = FakeSite(pages={A: [Answer(429)] * 5})
    scraper(store, site, browser(listing(A)))[0].run()
    assert store.unfinished_run("workingnomads")["_id"] == "r0001"
    assert store.unfinished_run() is None


def test_a_run_stored_without_a_source_counts_as_adzuna(store):
    store.runs.insert_one(
        {"_id": "r0001", "number": 1, "state": PARTIAL, "started_at": NOW, "stopped_at": None}
    )
    assert store.unfinished_run()["_id"] == "r0001"
    assert store.unfinished_run("workingnomads") is None


def test_an_ad_read_from_html_says_so_in_its_trail(store):
    site = FakeSite(
        pages={
            A: [Answer(200, bare_page("Data Engineer", "Posted 5 hours ago"))],
            B: [Answer(200, bare_page("Sales Lead", "Posted 3 weeks ago"))],
            C: [Answer(200, job_page("Old Job"))],
        }
    )
    machine, lines, _ = scraper(store, site, browser(listing(A, B, C)))
    assert machine.run() == COMPLETE
    assert lines[-3:] == [
        "    3      3      3           0        0",
        "",
        "The batch is complete. 2 ads were read from the page's HTML.",
    ]
    seen = {ad["title"]: (ad["posted_at"], ad["trail"]["sightings"][0]) for ad in store.ads.find()}
    date, first = seen["Data Engineer"]
    assert date == datetime(2026, 12, 4, 4, 0, tzinfo=UTC)
    assert (first["read_from"], first["estimated"]) == ("html", ["posted_at"])
    date, first = seen["Sales Lead"]
    assert date is None
    assert (first["read_from"], "estimated" in first) == ("html", False)
    assert (seen["Old Job"][1]["read_from"], "estimated" in seen["Old Job"][1]) == ("block", False)
    assert not any("/job/go/" in url for url, _, _ in site.asked)


def test_one_ad_from_html_is_counted_in_the_singular(store):
    site = FakeSite(pages={A: [Answer(200, bare_page("Data Engineer", "Posted 1 hour ago"))]})
    machine, lines, _ = scraper(store, site, browser(listing(A)))
    machine.run()
    assert lines[-1] == "The batch is complete. 1 ad was read from the page's HTML."


def test_a_date_from_html_never_replaces_one_the_ad_has(store):
    crawls = [
        bare_page("Data Engineer", "Posted 5 hours ago"),
        bare_page("Data Engineer", "Posted 2 days ago"),
        bare_page("Data Engineer", "Posted 3 weeks ago"),
        job_page("Data Engineer"),
        bare_page("Data Engineer", "Posted 1 hour ago"),
    ]
    site = FakeSite(pages={A: [Answer(200, page) for page in crawls]})
    dates = []
    for _ in crawls:
        machine, _, _ = scraper(store, site, browser(listing(A)))
        machine.run()
        dates.append(store.ads.find_one()["posted_at"])
    estimate = datetime(2026, 12, 4, 4, 0, tzinfo=UTC)
    stated = datetime(2026, 11, 27, 9, 46, 53, tzinfo=UTC)
    assert dates == [estimate, estimate, estimate, stated, stated]
    sightings = store.ads.find_one()["trail"]["sightings"]
    changed = ["posted_at" in sighting["changed"] for sighting in sightings]
    assert changed == [False, False, False, True, False]
    assert sightings[3]["changed"]["posted_at"] == estimate
    # Only the first sighting's estimate is the ad's date.
    assert [sighting.get("estimated") for sighting in sightings] == [["posted_at"]] + [None] * 4

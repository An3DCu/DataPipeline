"""Reading Working Nomads pages. All HTML here is hand-written. No test reaches the site."""

import json
from datetime import UTC, datetime

from datapipeline.schema import AD_FIELDS
from datapipeline.sources.workingnomads import (
    ad_from_posting,
    find_posting,
    job_id,
    job_links,
    plain_text,
)

LISTING = """<html><body><div id="app">
<a href="/jobs/data-engineer-acme-2000001">Data Engineer</a>
<a href="https://www.workingnomads.com/jobs/sales-lead-beispiel-2000002/">Sales Lead</a>
<a href="/jobs/data-engineer-acme-2000001">Data Engineer again</a>
<a href="/job/go/2000003/">Apply at the employer</a>
<a href="https://other.example/jobs/x-2000004">Another site</a>
<a href="/jobs">All jobs</a>
<a href="/jobs?category=development">A filter</a>
</div></body></html>"""


def posting(**changes):
    block = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Data Engineer",
        "datePosted": "2026-11-27T09:46:53+01:00",
        "validThrough": "2026-12-27T09:46:53+01:00",
        "description": "<p>Acme builds <b>pipelines</b>.</p>\n<ul><li>Python</li><li>SQL</li></ul>",
        "employmentType": "FULL_TIME",
        "industry": "Development",
        "hiringOrganization": {"@type": "Organization", "name": "Acme Remote"},
        "jobLocationType": "TELECOMMUTE",
        "applicantLocationRequirements": {"@type": "Country", "name": "Germany"},
    }
    block.update(changes)
    return block


def page_with(*blocks):
    scripts = "".join(
        f'<script type="application/ld+json">{json.dumps(block)}</script>' for block in blocks
    )
    return f"<html><head>{scripts}</head><body><h1>Job</h1></body></html>"


def test_the_listing_gives_on_site_job_pages_once_each_in_order():
    assert job_links(LISTING) == [
        "/jobs/data-engineer-acme-2000001",
        "/jobs/sales-lead-beispiel-2000002",
    ]


def test_a_job_id_comes_from_the_end_of_the_path():
    assert job_id("/jobs/data-engineer-acme-2000001") == "2000001"
    assert job_id("/job/go/2000003/") is None
    assert job_id("/jobs") is None


def test_the_posting_block_is_found_among_other_blocks():
    html = page_with({"@type": "Organization", "name": "Working Nomads"}, posting())
    assert find_posting(html)["title"] == "Data Engineer"


def test_a_posting_inside_a_graph_is_found():
    html = page_with({"@context": "https://schema.org", "@graph": [posting()]})
    assert find_posting(html)["title"] == "Data Engineer"


def test_a_page_without_a_posting_gives_none():
    assert find_posting("<html><body><h1>Job</h1></body></html>") is None
    broken = '<html><script type="application/ld+json">{not json</script></html>'
    assert find_posting(broken) is None


def test_every_field_comes_from_its_place():
    ad = ad_from_posting(posting(), "/jobs/data-engineer-acme-2000001")
    assert ad == {
        "source": "workingnomads",
        "source_id": "2000001",
        "country": "de",
        "category": "Development",
        "title": "Data Engineer",
        "company": "Acme Remote",
        "location": "Germany",
        "area": None,
        "lat": None,
        "lon": None,
        "snippet": "Acme builds pipelines. Python SQL",
        "salary_min": None,
        "salary_max": None,
        "currency": None,
        "salary_is_estimate": None,
        "contract_time": "full_time",
        "contract_type": None,
        "posted_at": datetime(2026, 11, 27, 8, 46, 53, tzinfo=UTC),
        "url": "https://www.workingnomads.com/jobs/data-engineer-acme-2000001",
    }
    assert list(ad) == list(AD_FIELDS)


def test_only_the_8_countries_get_a_code():
    path = "/jobs/x-1"
    eu = posting(applicantLocationRequirements={"@type": "Country", "name": "EU"})
    usa = posting(applicantLocationRequirements={"@type": "Country", "name": "USA"})
    assert (ad_from_posting(eu, path)["country"], ad_from_posting(eu, path)["location"]) == (
        None,
        "EU",
    )
    assert ad_from_posting(usa, path)["country"] == "us"
    nowhere = posting(applicantLocationRequirements=None)
    assert (
        ad_from_posting(nowhere, path)["country"],
        ad_from_posting(nowhere, path)["location"],
    ) == (
        None,
        None,
    )


def test_employment_types_map_where_they_match():
    path = "/jobs/x-1"
    part = ad_from_posting(posting(employmentType="PART_TIME"), path)
    contractor = ad_from_posting(posting(employmentType="CONTRACTOR"), path)
    other = ad_from_posting(posting(employmentType="INTERN"), path)
    assert (part["contract_time"], part["contract_type"]) == ("part_time", None)
    assert (contractor["contract_time"], contractor["contract_type"]) == (None, "contract")
    assert (other["contract_time"], other["contract_type"]) == (None, None)


def test_the_snippet_is_plain_text_cut_at_500():
    long = "<p>" + "word " * 200 + "</p>"
    snippet = ad_from_posting(posting(description=long), "/jobs/x-1")["snippet"]
    assert len(snippet) == 500
    assert snippet == ("word " * 100)[:500]
    assert "<" not in snippet


def test_tags_and_runs_of_space_go():
    assert plain_text("<p>One</p>\n\n  <p>two   three</p>") == "One two three"

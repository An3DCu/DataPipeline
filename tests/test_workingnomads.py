"""Reading Working Nomads pages. All HTML here is hand-written. No test reaches the site."""

import json
from datetime import UTC, datetime

import pytest

from datapipeline.schema import AD_FIELDS
from datapipeline.sources.workingnomads import (
    ad_from_posting,
    find_posting,
    job_id,
    job_links,
    plain_text,
    read_job_page,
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


FETCHED = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
PATH = "/jobs/data-engineer-acme-2000001"


def row(icon, text):
    return (
        '<div class="jd-meta-line"><div class="jd-meta-icon">'
        f'<i class="fa {icon}"></i></div> {text}</div>'
    )


def bare_page(
    title="Data Engineer",
    company="Acme Remote",
    place="Germany",
    contract="Full-time",
    posted="Posted 5 hours ago",
    head="",
):
    """A job page as the board writes it. `head` can hold a JobPosting block."""
    rows = row("fa-clock-o", contract) + (row("fa-map-marker", place) if place else "")
    rows += row("fa-briefcase", "Senior Level") + row("fa-calendar", posted)
    return f"""<html><head>
<meta property="og:title" content="[Remote Job] {title} at {company} | Working Nomads">{head}
</head><body>
<nav class="jd-breadcrumb"><a href="/jobs">Jobs</a><a href="/remote-x-jobs">Development</a></nav>
<h1>{title}</h1><div class="jd-meta-lines">{rows}</div>
<div class="jd-description"><p>Acme builds <b>pipelines</b>.</p><ul><li>Python</li></ul></div>
<div class="jd-similar-jobs"><div class="jd-meta-line"><i class="fa fa-map-marker"></i>Italy</div>
<a href="/job/go/2000001/">Apply</a></div></body></html>"""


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
        "salary_period": None,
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


def test_a_page_without_a_block_is_read_from_its_html():
    reading = read_job_page(bare_page(), PATH, FETCHED)
    assert (reading.read_from, reading.estimated) == ("html", ("posted_at",))
    given = {field: value for field, value in reading.fields.items() if value is not None}
    assert given == {
        "source": "workingnomads",
        "source_id": "2000001",
        "country": "de",
        "category": "Development",
        "title": "Data Engineer",
        "company": "Acme Remote",
        "location": "Germany",
        "snippet": "Acme builds pipelines. Python",
        "contract_time": "full_time",
        "posted_at": datetime(2026, 12, 4, 4, 0, tzinfo=UTC),
        "url": "https://www.workingnomads.com/jobs/data-engineer-acme-2000001",
    }
    assert list(reading.fields) == list(AD_FIELDS)


def test_a_block_wins_over_the_html():
    script = f'<script type="application/ld+json">{json.dumps(posting(title="From it"))}</script>'
    reading = read_job_page(bare_page(head=script), PATH, FETCHED)
    assert (reading.read_from, reading.estimated) == ("block", ())
    assert reading.fields["title"] == "From it"
    assert reading.fields["posted_at"] == datetime(2026, 11, 27, 8, 46, 53, tzinfo=UTC)


def test_the_place_is_the_page_row_and_never_the_first_country_of_the_block():
    countries = [{"@type": "Country", "name": name} for name in ("Austria", "Belgium", "Spain")]
    block = json.dumps(posting(applicantLocationRequirements=countries))
    script = f'<script type="application/ld+json">{block}</script>'
    fields = read_job_page(bare_page(place="EMEA", head=script), PATH, FETCHED).fields
    assert (fields["location"], fields["country"]) == ("EMEA", None)
    without_row = read_job_page(bare_page(place=None, head=script), PATH, FETCHED).fields
    assert (without_row["location"], without_row["country"]) == ("Austria, Belgium, Spain", None)


@pytest.mark.parametrize(
    ("place", "country"),
    [("USA", "us"), ("UK", "gb"), ("USA, Canada", None), ("Anywhere", None), ("Spain", None)],
)
def test_a_country_needs_a_row_that_names_only_it(place, country):
    fields = read_job_page(bare_page(place=place), PATH, FETCHED).fields
    assert (fields["location"], fields["country"]) == (place, country)


def test_the_place_is_not_the_sidebars_short_list():
    short = f'<div class="jd-sidebar"><div class="jd-meta-lines">{row("fa-map-marker", "UK")}</div>'
    page = bare_page(place="UK, Spain").replace("<h1>", f"{short}</div><h1>")
    page = page.replace(
        '</h1><div class="jd-meta-lines">',
        '</h1><div class="jd-mobile-meta jd-meta-lines-box"><div class="jd-meta-lines">',
    )
    assert read_job_page(page, PATH, FETCHED).fields["location"] == "UK, Spain"


def test_a_folded_list_of_places_is_read_in_full_without_its_button():
    folded = (
        '<div class="jd-loc"><span class="jd-loc__text">Spain, UK'
        '<span class="jd-loc__rest" hidden> , Norway</span></span>'
        '<button class="jd-loc__toggle">Show all 3 locations</button></div>'
    )
    assert read_job_page(bare_page(place=folded), PATH, FETCHED).fields["location"] == (
        "Spain, UK, Norway"
    )


@pytest.mark.parametrize(
    ("posted", "date"),
    [
        ("Posted 30 minutes ago", datetime(2026, 12, 4, 8, 30, tzinfo=UTC)),
        ("Posted 1 hour ago", datetime(2026, 12, 4, 8, 0, tzinfo=UTC)),
        ("Posted 2 days ago", datetime(2026, 12, 2, 9, 0, tzinfo=UTC)),
        ("Posted 2 weeks ago", None),
        ("Posted recently", None),
    ],
)
def test_a_date_is_worked_out_from_minutes_hours_or_days(posted, date):
    reading = read_job_page(bare_page(posted=posted), PATH, FETCHED)
    assert reading.fields["posted_at"] == date
    assert reading.estimated == (("posted_at",) if date else ())


@pytest.mark.parametrize(
    ("contract", "time", "kind"),
    [
        ("Part-time", "part_time", None),
        ("Freelance / Contract", None, "contract"),
        ("Internship", None, None),
    ],
)
def test_the_contract_row_maps_like_the_block(contract, time, kind):
    fields = read_job_page(bare_page(contract=contract), PATH, FETCHED).fields
    assert (fields["contract_time"], fields["contract_type"]) == (time, kind)


def test_a_title_keeps_its_own_punctuation_and_the_word_at():
    fields = read_job_page(bare_page(title="Engineer at Scale : Data"), PATH, FETCHED).fields
    assert (fields["title"], fields["company"]) == ("Engineer at Scale : Data", "Acme Remote")


def test_a_page_that_names_no_title_and_company_gives_no_ad():
    assert read_job_page("<html><body><h1>Job</h1></body></html>", PATH, FETCHED) is None
    other = bare_page().replace("[Remote Job] Data Engineer at", "[Remote Job] Something else at")
    assert read_job_page(other, PATH, FETCHED) is None


def test_a_posting_date_keeps_the_milliseconds_mongodb_can_hold():
    fine = posting(datePosted="2026-11-27T09:46:53.123456+01:00")
    assert ad_from_posting(fine, "/jobs/x-1")["posted_at"] == datetime(
        2026, 11, 27, 8, 46, 53, 123000, tzinfo=UTC
    )


def salary(low=90000, high=120000.5, unit="YEAR", currency="USD"):
    value = {"@type": "QuantitativeValue", "minValue": low, "maxValue": high, "unitText": unit}
    return {"@type": "MonetaryAmount", "currency": currency, "value": value}


PAY = ("salary_min", "salary_max", "currency", "salary_is_estimate", "salary_period")
NO_PAY = (None, None, None, None, None)


@pytest.mark.parametrize(
    ("stated", "pay"),
    [
        (salary(), (90000.0, 120000.5, "USD", False, "year")),
        (salary(22, 30, "HOUR"), (22.0, 30.0, "USD", False, "hour")),
        (salary(40000, 50000, "MONTH", "PHP"), (40000.0, 50000.0, "PHP", False, "month")),
        (salary(500, 600, "WEEK"), (500.0, 600.0, "USD", False, None)),
        (salary(high=None), (90000.0, None, "USD", False, "year")),
        (salary(low=9, high=5), (9.0, 5.0, "USD", False, "year")),
        (salary(currency=None), NO_PAY),
        (salary(low=None, high=None), NO_PAY),
        (None, NO_PAY),
    ],
)
def test_the_pay_comes_from_the_block(stated, pay):
    ad = ad_from_posting(posting(baseSalary=stated), "/jobs/x-1")
    assert tuple(ad[field] for field in PAY) == pay


def test_a_pay_row_without_a_block_behind_it_is_not_read():
    script = f'<script type="application/ld+json">{json.dumps(posting())}</script>'
    page = bare_page(head=script).replace(
        row("fa-briefcase", "Senior Level"), row("fa-money", "$150 per 10-second video")
    )
    fields = read_job_page(page, PATH, FETCHED).fields
    assert tuple(fields[field] for field in PAY) == NO_PAY

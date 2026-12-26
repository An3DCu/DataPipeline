"""The names and bytes of the files the archive gets. The pages are hand-built."""

from datetime import UTC, datetime

import pytest

from datapipeline.raw.files import adzuna_page, board_page, read_file, robots_page
from datapipeline.trail import page_sha256

AT = datetime(2020, 1, 1, 12, 30, tzinfo=UTC)
# Adzuna writes no spaces. It writes every letter outside ASCII as a code.
RECEIVED = b'{"count":2,"results":[{"title":"K\\u00f6chin \\u0141","salary_min":12.5}]}'


def page(received, body, **fields):
    record = {"_id": "abc", "run": "r0001", "fetched_at": AT, "sha256": page_sha256(received)}
    return record | {"body": body} | fields


def test_an_adzuna_page_gets_its_received_bytes_back():
    body = {"count": 2, "results": [{"title": "Köchin Ł", "salary_min": 12.5}]}
    request = {"country": "de", "category": "it-jobs", "page": 3}
    file = adzuna_page(page(RECEIVED, body, request=request))
    assert file.name == "adzuna/r0001/de/it-jobs/03.json"
    assert file.body == RECEIVED
    assert file.has_its_hash()


def test_a_page_that_comes_out_different_has_not_its_hash():
    request = {"country": "de", "category": "it-jobs", "page": 10}
    file = adzuna_page(page(RECEIVED, {"count": 3}, request=request))
    assert (file.name[-7:], file.has_its_hash()) == ("10.json", False)


@pytest.mark.parametrize(
    ("kind", "url", "name"),
    [
        ("listing", "https://example.org/jobs", "listing.html"),
        ("job", "https://example.org/jobs/cook-nord-7", "jobs/cook-nord-7.html"),
        ("job", "https://example.org/jobs/cook-nord-7/", "jobs/cook-nord-7.html"),
    ],
)
def test_a_job_board_page_is_named_after_its_link(kind, url, name):
    text = "<h1>Köchin</h1>"
    file = board_page(page(text.encode(), text, kind=kind, request={"url": url}))
    assert (file.name, file.has_its_hash()) == (f"workingnomads/r0001/{name}", True)


def test_robots_txt_sits_beside_the_pages():
    text = "User-agent: *\nDisallow:\n"
    file = robots_page(page(text.encode(), text))
    assert (file.name, file.has_its_hash()) == ("workingnomads/r0001/robots.txt", True)


@pytest.mark.parametrize("source", ["document", "scan"])
def test_a_file_keeps_its_name_and_bytes(source):
    body = b"\x00%PDF"
    record = {
        "_id": "abc",
        "source": source,
        "run": "r0002",
        "name": "żuraw plan.pdf",
        "bytes": body,
        "sha256": page_sha256(body),
        "read_at": AT,
        "unreadable": True,
    }
    file = read_file(record)
    assert (file.name, file.body) == (f"{source}/r0002/żuraw plan.pdf", body)
    assert file.details() == {
        "sha256": page_sha256(body),
        "fetched-at": "2020-01-01T12:30:00+00:00",
        "raw-id": "abc",
    }

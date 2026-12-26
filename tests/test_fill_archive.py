"""The archive stage on hand-built pages. The store tests use a bucket of their own."""

from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from datapipeline.config import ArchiveSettings
from datapipeline.fill_archive import Archiver, left_out_lines
from datapipeline.raw import s3
from datapipeline.raw.files import adzuna_bytes
from datapipeline.raw.s3 import WrongHash
from datapipeline.trail import page_sha256

AT = datetime(2020, 1, 1, tzinfo=UTC)
NEXT = "The next run archive sends what's missing."


def test_a_damaged_file_does_not_stop_the_client():
    # boto3 raises on its own checksum unless it's told not to. The file could never be replaced.
    config = s3.connect(ArchiveSettings("127.0.0.1", 1, "made-up", "made-up")).meta.config
    assert config.response_checksum_validation == "when_required"
    assert (config.connect_timeout, config.read_timeout) == (3, 30)
    assert config.retries["total_max_attempts"] == 1


def test_what_was_left_out_is_named():
    one = ["adzuna/r0020/de/it-jobs/03.json"]
    assert left_out_lines(one) == [
        "1 page doesn't have its hash any more. It isn't in the archive.",
        "  adzuna/r0020/de/it-jobs/03.json",
    ]
    two = [*one, "scan/r0001/a.jpg"]
    assert left_out_lines(two)[0] == (
        "2 files don't have their hash any more. They aren't in the archive."
    )


def fill(store):
    """Two Adzuna pages, a listing, a job, robots.txt, a document and a scan."""
    run = store.start_run(AT)
    for number in (1, 2):
        request = {"country": "de", "category": "it-jobs", "page": number}
        body = {"count": number, "results": []}
        store.save_page(run, request, adzuna_bytes(body), AT)
    board = store.start_run(AT, "workingnomads")
    url = "https://example.org/jobs"
    for kind, link in (("listing", url), ("job", f"{url}/cook-7")):
        text = f"<p>{kind}</p>"
        store.pages.insert_one(
            {
                "source": "workingnomads",
                "run": board,
                "kind": kind,
                "request": {"url": link},
                "body": text,
                "sha256": page_hash(text),
                "fetched_at": AT,
            }
        )
    store.save_robots(board, "example.org", f"{url}/robots.txt", 200, b"User-agent: *\n", AT)
    store.save_file(run, "document", "plan.pdf", "pdf", b"%PDF", "text", AT)
    store.save_file(run, "scan", "broken ł.jpg", "jpeg", b"\xff\xd8", None, AT)


def page_hash(text):
    return page_sha256(text.encode())


NAMES = [
    "adzuna/r0001/de/it-jobs/01.json",
    "adzuna/r0001/de/it-jobs/02.json",
    "document/r0001/plan.pdf",
    "scan/r0001/broken ł.jpg",
    "workingnomads/r0002/jobs/cook-7.html",
    "workingnomads/r0002/listing.html",
    "workingnomads/r0002/robots.txt",
]


def names(archive, prefix=""):
    found = archive.client.list_objects_v2(Bucket=archive.bucket, Prefix=prefix)
    return [one["Key"] for one in found.get("Contents", [])]


def run(store, archive):
    lines = []
    return Archiver(store, archive, out=lines.append).run(), lines


@pytest.mark.stores
def test_every_file_goes_in_once(store, archive):
    fill(store)
    done, lines = run(store, archive)
    assert done
    assert lines == [
        "Archiving 7 files from the raw store.",
        "",
        "source          files   sent  there      size",
        "adzuna              2      2      0    0.0 MB",
        "workingnomads       3      3      0    0.0 MB",
        "document            1      1      0    0.0 MB",
        "scan                1      1      0    0.0 MB",
        "all                 7      7      0    0.0 MB",
        "",
        "Every file was read back and has its hash.",
        "The archive is complete.",
    ]
    assert names(archive) == NAMES
    done, lines = run(store, archive)
    assert done
    assert lines[7] == "all                 7      0      7    0.0 MB"


@pytest.mark.stores
def test_a_file_reads_back_as_it_was_received(store, archive):
    fill(store)
    run(store, archive)
    page = store.pages.find_one({"request.page": 2})
    found = archive.client.get_object(Bucket=archive.bucket, Key=NAMES[1])
    assert found["Body"].read() == b'{"count":2,"results":[]}'
    assert found["Metadata"] == {
        "sha256": page["sha256"],
        "fetched-at": "2020-01-01T00:00:00+00:00",
        "raw-id": str(page["_id"]),
    }


@pytest.mark.stores
def test_a_changed_file_is_sent_again(store, archive):
    fill(store)
    run(store, archive)
    details = archive.client.head_object(Bucket=archive.bucket, Key=NAMES[0])["Metadata"]
    archive.client.put_object(
        Bucket=archive.bucket, Key=NAMES[0], Body=b"damaged", Metadata=details
    )
    done, lines = run(store, archive)
    assert done
    assert lines[3] == "adzuna              2      1      1    0.0 MB"
    assert archive.read(NAMES[0]) == b'{"count":1,"results":[]}'


@pytest.mark.stores
def test_a_page_without_its_hash_stays_out(store, archive):
    fill(store)
    store.pages.update_one({"request.page": 2}, {"$set": {"body.count": 3}})
    done, lines = run(store, archive)
    assert not done
    assert lines[-2:] == [
        "1 page doesn't have its hash any more. It isn't in the archive.",
        f"  {NAMES[1]}",
    ]
    assert lines[3] == "adzuna              2      1      0    0.0 MB"
    assert names(archive) == [name for name in NAMES if name != NAMES[1]]


@pytest.mark.stores
def test_a_good_copy_stays_when_mongodb_loses_the_hash(store, archive):
    fill(store)
    run(store, archive)
    store.pages.update_one({"request.page": 2}, {"$set": {"body.count": 3}})
    done, lines = run(store, archive)
    assert done
    assert lines[3] == "adzuna              2      0      2    0.0 MB"
    assert archive.read(NAMES[1]) == b'{"count":2,"results":[]}'


@pytest.mark.stores
def test_one_source_can_be_deleted_alone(store, archive):
    fill(store)
    run(store, archive)
    keys = [{"Key": name} for name in names(archive, "adzuna/")]
    archive.client.delete_objects(Bucket=archive.bucket, Delete={"Objects": keys})
    assert names(archive) == NAMES[2:]


@pytest.mark.stores
def test_an_empty_store_has_nothing_to_archive(store, archive):
    line = "The store holds no pages or files. Nothing was archived."
    assert run(store, archive) == (False, [line])


class Broken:
    def __init__(self, problem):
        self.problem = problem

    def open(self):
        raise self.problem


@pytest.mark.stores
@pytest.mark.parametrize(
    ("problem", "line"),
    [
        (
            ClientError({"Error": {"Code": "NoSuchBucket", "Message": "secret"}}, "PutObject"),
            "The archive stopped with error NoSuchBucket.",
        ),
        (
            EndpointConnectionError(endpoint_url="http://made-up"),
            "The archive stopped with error EndpointConnectionError.",
        ),
        (WrongHash(), "The archive stopped with error WrongHash."),
        (KeyboardInterrupt(), "The run was stopped by hand."),
    ],
)
def test_a_problem_says_what_the_next_run_does(store, problem, line):
    fill(store)
    done, lines = run(store, Broken(problem))
    assert (done, lines[1:]) == (False, [f"{line} {NEXT}"])

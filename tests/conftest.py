"""Hand-built Adzuna results and pages. The store tests share the store fixture here.

Nothing here came from Adzuna.
"""

import contextlib
import json

import pytest

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.config import archive_settings, load_settings, mongo_settings, mysql_settings
from datapipeline.raw import s3
from datapipeline.raw.mongo import RawStore, connect
from datapipeline.tables import mysql


@contextlib.contextmanager
def no_ctrl_c_gets_out():
    """A Ctrl+C that gets out of the code would end pytest. This turns it into a failed test."""
    try:
        yield
    except KeyboardInterrupt:
        pytest.fail("The Ctrl+C got out.")


def adzuna_result(**changes):
    """One result in the shape Adzuna's search answers with."""
    result = {
        "__CLASS__": "Adzuna::API::Response::Job",
        "id": "4000000001",
        "title": "Data Engineer (m/w/d)",
        "company": {"__CLASS__": "Adzuna::API::Response::Company", "display_name": "Beispiel GmbH"},
        "location": {
            "__CLASS__": "Adzuna::API::Response::Location",
            "display_name": "Berlin, Deutschland",
            "area": ["Deutschland", "Berlin"],
        },
        "latitude": 52.52,
        "longitude": 13.405,
        "description": "Wir suchen eine Data Engineer...",
        "salary_min": 55000,
        "salary_max": 70000,
        "salary_is_predicted": "1",
        "contract_time": "full_time",
        "contract_type": "permanent",
        "created": "2026-11-28T09:12:00Z",
        "redirect_url": "https://www.adzuna.de/details/4000000001",
        "adref": "made-up-adref",
        "category": {
            "__CLASS__": "Adzuna::API::Response::Category",
            "tag": "it-jobs",
            "label": "IT-Stellen",
        },
    }
    result.update(changes)
    return result


def adzuna_page(results):
    """A whole page as bytes. That's how a page arrives over the wire."""
    body = {
        "__CLASS__": "Adzuna::API::Response::JobSearchResults",
        "count": len(results),
        "mean": 60000,
        "results": results,
    }
    return json.dumps(body).encode("utf-8")


@pytest.fixture
def result():
    return adzuna_result()


def raw_collections(store):
    """Every collection the store tests write to. Each is dropped before and after."""
    return (
        store.runs,
        store.pages,
        store.ads,
        store.calls,
        store.robots,
        store.files,
        store.media_files,
        store.media_chunks,
        store.transcripts,
        store.frames,
    )


def drop_test_tables(tables):
    with tables.connection.cursor() as cursor:
        for suffix in ("_new", "_old", ""):
            tables._drop(cursor, suffix)


@pytest.fixture
def tables():
    """Clean tables whose names start with test_. They are dropped before and after.

    Compose must be running.
    """
    tables = mysql.CleanTables(mysql.connect(mysql_settings(load_settings())), prefix="test_")
    drop_test_tables(tables)
    yield tables
    if tables.connection.open:
        tables.connection.close()
    tables.connection.connect()
    drop_test_tables(tables)
    tables.connection.close()


def empty_bucket(archive):
    archive.open()
    found = archive.client.list_objects_v2(Bucket=archive.bucket).get("Contents", [])
    for one in found:
        archive.client.delete_object(Bucket=archive.bucket, Key=one["Key"])
    archive.client.delete_bucket(Bucket=archive.bucket)


@pytest.fixture
def archive():
    """An archive whose bucket is called test-raw. It's emptied before and after.

    Compose must be running.
    """
    archive = s3.Archive(s3.connect(archive_settings(load_settings())), bucket="test-raw")
    empty_bucket(archive)
    yield archive
    empty_bucket(archive)


@pytest.fixture
def clean_ads():
    """clean.ads under the name test.clean.ads. It's dropped before and after.

    Compose must be running.
    """
    clean = CleanAds(connect(mongo_settings(load_settings())), prefix="test.clean")
    for collection in (clean.ads, clean.new):
        collection.drop()
    yield clean
    for collection in (clean.ads, clean.new):
        collection.drop()


@pytest.fixture
def store():
    """A raw store in test.raw.* collections. They are dropped before and after.

    Compose must be running.
    """
    db = connect(mongo_settings(load_settings()))
    store = RawStore(db, prefix="test.raw")
    for collection in raw_collections(store):
        collection.drop()
    store.ensure_indexes()
    yield store
    for collection in raw_collections(store):
        collection.drop()

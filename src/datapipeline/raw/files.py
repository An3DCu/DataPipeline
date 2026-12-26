"""The files the archive holds. Each one is a raw page or file as it was received.

A name starts with the source and the run. The archive can then drop one source by its name.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from datapipeline.raw.mongo import RawStore
from datapipeline.schema import SOURCE as ADZUNA
from datapipeline.sources import documents, ocr, workingnomads
from datapipeline.trail import page_sha256

SOURCES = (ADZUNA, workingnomads.SOURCE, documents.SOURCE, ocr.SOURCE)


@dataclass(frozen=True)
class RawFile:
    """`sha256` was taken when the file was received."""

    name: str
    body: bytes
    sha256: str
    fetched_at: datetime
    raw_id: str

    def has_its_hash(self) -> bool:
        return page_sha256(self.body) == self.sha256

    def details(self) -> dict[str, str]:
        """What the archive keeps beside the file."""
        return {
            "sha256": self.sha256,
            "fetched-at": self.fetched_at.isoformat(),
            "raw-id": self.raw_id,
        }


def adzuna_bytes(body: dict[str, Any]) -> bytes:
    """Writes a parsed page the way Adzuna does. The page's hash shows whether it worked."""
    return json.dumps(body, separators=(",", ":")).encode()


def _raw_file(name: str, body: bytes, record: dict[str, Any], at: str) -> RawFile:
    return RawFile(name, body, record["sha256"], record[at], str(record["_id"]))


def adzuna_page(page: dict[str, Any]) -> RawFile:
    request = page["request"]
    place = f"{request['country']}/{request['category']}/{request['page']:02}"
    name = f"{ADZUNA}/{page['run']}/{place}.json"
    return _raw_file(name, adzuna_bytes(page["body"]), page, "fetched_at")


def board_page(page: dict[str, Any]) -> RawFile:
    """The job board's listing or one job. A job is named after the end of its link."""
    job = page["request"]["url"].rstrip("/").rsplit("/", 1)[-1]
    place = f"jobs/{job}" if page["kind"] == "job" else page["kind"]
    name = f"{workingnomads.SOURCE}/{page['run']}/{place}.html"
    return _raw_file(name, page["body"].encode(), page, "fetched_at")


def robots_page(page: dict[str, Any]) -> RawFile:
    name = f"{workingnomads.SOURCE}/{page['run']}/robots.txt"
    return _raw_file(name, page["body"].encode(), page, "fetched_at")


def read_file(file: dict[str, Any]) -> RawFile:
    name = f"{file['source']}/{file['run']}/{file['name']}"
    return _raw_file(name, file["bytes"], file, "read_at")


def raw_files(store: RawStore, source: str) -> Iterator[RawFile]:
    """Every file of one source."""
    makers: dict[str, list[tuple[Any, Callable[[dict[str, Any]], RawFile]]]] = {
        ADZUNA: [(store.pages_of(ADZUNA), adzuna_page)],
        workingnomads.SOURCE: [
            (store.pages_of(workingnomads.SOURCE), board_page),
            (store.robots.find(), robots_page),
        ],
        documents.SOURCE: [(store.files_of(documents.SOURCE), read_file)],
        ocr.SOURCE: [(store.files_of(ocr.SOURCE), read_file)],
    }
    for records, make in makers[source]:
        for record in records:
            yield make(record)


def count_files(store: RawStore) -> int:
    pages = sum(store.count_pages(source) for source in (ADZUNA, workingnomads.SOURCE))
    files = sum(store.count_files(source) for source in (documents.SOURCE, ocr.SOURCE))
    return pages + files + store.robots.count_documents({})

"""The raw store in MongoDB.

The collections are raw.runs, raw.pages, raw.ads, raw.calls, raw.robots and raw.files.
Media bytes live in the GridFS bucket raw.media. Transcript chunks live in raw.transcripts.
Film frames live in raw.frames.
The prefix can change.
The store tests use collections of their own that way.
"""

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from gridfs import GridFSBucket
from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.cursor import Cursor
from pymongo.database import Database

from datapipeline.budget import month_start, next_month_start
from datapipeline.config import MongoSettings
from datapipeline.runs import COMPLETE, PARTIAL, RUNNING, STATES, next_run_id
from datapipeline.schema import ad_from_adzuna, ad_id, changed_fields
from datapipeline.sources import workingnomads
from datapipeline.trail import new_trail, page_sha256, sighting

# The query parameters that carry the account's id and key.
KEY_NAMES = {"app_id", "app_key"}

ADZUNA = "adzuna"


def _of_source(source: str) -> dict[str, Any]:
    """A query for one source. Records stored before the source field are Adzuna's."""
    if source == ADZUNA:
        return {"$or": [{"source": ADZUNA}, {"source": {"$exists": False}}]}
    return {"source": source}


def connect(settings: MongoSettings) -> Database:
    """Opens the pipeline's database with the app account."""
    client = MongoClient(
        host=settings.host,
        port=settings.port,
        username=settings.user,
        password=settings.password,
        authSource=settings.database,
        tz_aware=True,
        serverSelectionTimeoutMS=3000,
    )
    return client[settings.database]


def _grouped(pairs: Iterable[tuple[str, Any]]) -> dict[str, list[Any]]:
    groups: dict[str, list[Any]] = {}
    for name, value in pairs:
        groups.setdefault(name, []).append(value)
    return groups


def _keep_stored(
    existing: dict[str, Any],
    fields: dict[str, Any],
    read: dict[str, Any] | None,
    fill_only: tuple[str, ...],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Puts back each stored value that a field in `fill_only` can't replace."""
    kept = {name: existing[name] for name in fill_only if existing.get(name) is not None}
    if read and kept:
        used = [name for name in read.get("estimated", []) if name not in kept]
        read = {name: value for name, value in read.items() if name != "estimated"}
        read |= {"estimated": used} if used else {}
    return {**fields, **kept}, read


class RawStore:
    def __init__(self, db: Database, prefix: str = "raw") -> None:
        self.runs = db[f"{prefix}.runs"]
        self.pages = db[f"{prefix}.pages"]
        self.ads = db[f"{prefix}.ads"]
        self.calls = db[f"{prefix}.calls"]
        self.robots = db[f"{prefix}.robots"]
        self.files = db[f"{prefix}.files"]
        self.media = GridFSBucket(db, bucket_name=f"{prefix}.media")
        self.media_files = db[f"{prefix}.media.files"]
        self.media_chunks = db[f"{prefix}.media.chunks"]
        self.transcripts = db[f"{prefix}.transcripts"]
        self.frames = db[f"{prefix}.frames"]

    def ensure_indexes(self) -> None:
        self.runs.create_index([("number", DESCENDING)], unique=True)
        self.pages.create_index([("run", ASCENDING)])
        self.ads.create_index([("country", ASCENDING), ("category", ASCENDING)])
        self.ads.create_index([("last_seen", ASCENDING)])
        self.calls.create_index([("at", ASCENDING)])
        self.robots.create_index([("site", ASCENDING), ("fetched_at", DESCENDING)])
        self.files.create_index([("run", ASCENDING)])
        self.files.create_index([("source", ASCENDING), ("sha256", ASCENDING)])
        self.media_files.create_index([("metadata.sha256", ASCENDING)])
        self.transcripts.create_index([("file", ASCENDING), ("chunk", ASCENDING)])
        self.frames.create_index([("file", ASCENDING), ("number", ASCENDING)])

    def record_call(
        self, run_id: str, request: dict[str, Any], status: int | None, at: datetime
    ) -> None:
        """Counts one request sent to Adzuna. `status` is None when no answer came back."""
        if KEY_NAMES & request.keys():
            raise ValueError("A call's request must never hold the Adzuna id or key.")
        self.calls.insert_one({"run": run_id, "request": dict(request), "status": status, "at": at})

    def save_robots(
        self,
        run_id: str,
        site: str,
        url: str,
        status: int | None,
        body: bytes,
        at: datetime,
    ) -> Any:
        """Keeps one fetch of a site's robots.txt with the hash of the bytes received."""
        result = self.robots.insert_one(
            {
                "site": site,
                "run": run_id,
                "url": url,
                "status": status,
                "body": body.decode("utf-8", errors="replace"),
                "sha256": page_sha256(body),
                "fetched_at": at,
            }
        )
        return result.inserted_id

    def save_file(
        self,
        run_id: str,
        source: str,
        name: str,
        kind: str,
        body: bytes,
        text: str | None,
        at: datetime,
        extra: dict[str, Any] | None = None,
    ) -> tuple[Any, str]:
        """Keeps one file as received. Its text and the hash of its bytes are kept with it.

        A file that couldn't be read has no text and is marked unreadable. A stage can add
        fields of its own in extra. The scans stage adds the language and the pages.
        """
        sha = page_sha256(body)
        result = self.files.insert_one(
            {
                "source": source,
                "run": run_id,
                "name": name,
                "kind": kind,
                "size": len(body),
                "sha256": sha,
                "bytes": body,
                "text": text,
                "unreadable": text is None,
                "read_at": at,
                **(extra or {}),
            }
        )
        return result.inserted_id, sha

    def put_media(self, run_id: str, source: str, role: str, name: str, body: bytes) -> Any:
        """Keeps media bytes in GridFS once per sha256. Returns the GridFS id.

        Bytes stored before are found by their hash and not stored again.
        """
        sha = page_sha256(body)
        found = self.media_files.find_one({"metadata.sha256": sha}, {"_id": True})
        if found is not None:
            return found["_id"]
        metadata = {"source": source, "role": role, "sha256": sha, "run": run_id}
        return self.media.upload_from_stream(name, body, metadata=metadata)

    def media_bytes(self, file_id: Any) -> bytes:
        return self.media.open_download_stream(file_id).read()

    def find_media_record(self, source: str, sha256: str) -> dict[str, Any] | None:
        """The record a media stage made for these bytes. None when it hasn't seen them."""
        return self.files.find_one({"source": source, "sha256": sha256})

    def add_sighting(self, record_id: Any, run_id: str, at: datetime) -> None:
        """Notes that a later run read the same bytes again."""
        self.files.update_one(
            {"_id": record_id}, {"$push": {"sightings": {"run": run_id, "at": at}}}
        )

    def save_media_record(self, record: dict[str, Any]) -> Any:
        return self.files.insert_one(record).inserted_id

    def save_chunks(self, chunks: list[dict[str, Any]]) -> None:
        """Keeps a file's transcript chunks. They're written before the file's own record."""
        if chunks:
            self.transcripts.insert_many(chunks)

    def save_frames(self, frames: list[dict[str, Any]]) -> None:
        """Keeps a film's frames. They're written before the film's own record."""
        if frames:
            self.frames.insert_many(frames)

    def frame_count(self, file_id: Any) -> int:
        return self.frames.count_documents({"file": file_id})

    def chunks_of(self, file_id: Any) -> list[dict[str, Any]]:
        return list(self.transcripts.find({"file": file_id}, sort=[("chunk", ASCENDING)]))

    def calls_used(self, at: datetime) -> int:
        """The calls sent in the UTC month that holds `at`."""
        window = {"$gte": month_start(at), "$lt": next_month_start(at)}
        return self.calls.count_documents({"at": window})

    def start_run(self, at: datetime, source: str = ADZUNA) -> str:
        """Adds a run in the running state and returns its id. Every source shares one count."""
        last = self.runs.find_one(sort=[("number", DESCENDING)])
        run_id = next_run_id(last["_id"] if last else None)
        self.runs.insert_one(
            {
                "_id": run_id,
                "number": int(run_id[1:]),
                "source": source,
                "state": RUNNING,
                "started_at": at,
                "finished_at": None,
                "stopped_at": None,
            }
        )
        return run_id

    def unfinished_run(self, source: str = ADZUNA) -> dict[str, Any] | None:
        """The newest run of a source that is partial or was left running.

        It is None when every run finished. A run stored without a source is Adzuna's.
        """
        return self.runs.find_one(
            {"state": {"$in": [PARTIAL, RUNNING]}, **_of_source(source)},
            sort=[("number", DESCENDING)],
        )

    def reopen_run(self, run_id: str) -> None:
        """Puts an unfinished run back to running before it resumes."""
        self.runs.update_one(
            {"_id": run_id},
            {"$set": {"state": RUNNING, "finished_at": None, "stopped_at": None}},
        )

    def pages_done(self, run_id: str) -> list[tuple[dict[str, Any], int]]:
        """Each page a run already holds. A page comes back as its request and its ad count."""
        cursor = self.pages.find({"run": run_id}, {"request": True, "ad_count": True})
        return [(page["request"], page["ad_count"]) for page in cursor]

    def finish_run(
        self, run_id: str, state: str, at: datetime, stopped_at: dict[str, Any] | None = None
    ) -> None:
        """Sets the run's final state. A partial run keeps the request it stopped at."""
        if state not in STATES:
            raise ValueError(f"{state!r} isn't a run state.")
        self.runs.update_one(
            {"_id": run_id},
            {"$set": {"state": state, "finished_at": at, "stopped_at": stopped_at}},
        )

    def save_page(
        self, run_id: str, request: dict[str, Any], body: bytes, at: datetime
    ) -> tuple[Any, str, dict[str, Any]]:
        """Keeps one page as parsed JSON with the hash of the bytes received."""
        parsed = json.loads(body)
        sha = page_sha256(body)
        result = self.pages.insert_one(
            {
                "source": ADZUNA,
                "run": run_id,
                "request": dict(request),
                "fetched_at": at,
                "sha256": sha,
                "ad_count": len(parsed.get("results", [])),
                "body": parsed,
            }
        )
        return result.inserted_id, sha, parsed

    def save_html_page(
        self,
        run_id: str,
        source: str,
        kind: str,
        request: dict[str, Any],
        body: bytes,
        at: datetime,
        extra: dict[str, Any] | None = None,
    ) -> tuple[Any, str]:
        """Keeps one HTML page as text with the hash of the bytes received."""
        sha = page_sha256(body)
        result = self.pages.insert_one(
            {
                "source": source,
                "kind": kind,
                "run": run_id,
                "request": dict(request),
                "fetched_at": at,
                "sha256": sha,
                **(extra or {}),
                "body": body.decode("utf-8", errors="replace"),
            }
        )
        return result.inserted_id, sha

    def record_ad(
        self,
        run_id: str,
        page_id: Any,
        sha: str,
        request: dict[str, Any],
        fields: dict[str, Any],
        at: datetime,
        read: dict[str, Any] | None = None,
        fill_only: tuple[str, ...] = (),
    ) -> str:
        """Adds an ad or gives a stored one a sighting. Returns "new" or "seen_again".

        An ad seen again takes the newest values. Its sighting lists the old value of
        every field that changed. A field in `fill_only` never replaces a stored value.
        """
        key = ad_id(fields["source"], fields["source_id"])
        existing = self.ads.find_one({"_id": key})
        if existing is None:
            first = sighting(run_id, page_id, sha, request, at, read=read)
            self.ads.insert_one(
                {
                    "_id": key,
                    **fields,
                    "first_seen": run_id,
                    "last_seen": run_id,
                    "times_seen": 1,
                    "trail": new_trail(first, fields["source"]),
                }
            )
            return "new"
        fields, read = _keep_stored(existing, fields, read, fill_only)
        changed = changed_fields(existing, fields)
        self.ads.update_one(
            {"_id": key},
            {
                "$set": {**fields, "last_seen": run_id},
                "$inc": {"times_seen": 1},
                "$push": {
                    "trail.sightings": sighting(run_id, page_id, sha, request, at, changed, read)
                },
            },
        )
        return "seen_again"

    def pages_of(self, source: str) -> Cursor:
        return self.pages.find(_of_source(source))

    def count_pages(self, source: str) -> int:
        return self.pages.count_documents(_of_source(source))

    def files_of(self, source: str) -> Cursor:
        return self.files.find({"source": source})

    def count_files(self, source: str) -> int:
        return self.files.count_documents({"source": source})

    def all_ads(self) -> list[dict[str, Any]]:
        """Every raw ad with its trail."""
        return list(self.ads.find())

    def run_days(self) -> dict[str, str]:
        """The day each run ended. A run without an end counts with the day it started."""
        found = self.runs.find({}, {"started_at": True, "finished_at": True})
        return {run["_id"]: f"{run['finished_at'] or run['started_at']:%Y-%m-%d}" for run in found}

    def film_parts(self) -> list[dict[str, Any]]:
        """What the films say in parts of about a minute. The MP3s say the same and stay out."""
        order = [("title", ASCENDING), ("start", ASCENDING), ("_id", ASCENDING)]
        return list(self.transcripts.find({"source": "video"}).sort(order))

    def photos(self) -> list[dict[str, Any]]:
        """Every photo's entry in the manifest."""
        order = [("manifest.title", ASCENDING), ("_id", ASCENDING)]
        return list(self.files.find({"source": "image"}, {"manifest": True}).sort(order))

    def last_complete_runs(self) -> dict[str, str]:
        """The last complete sweep and the last complete crawl under the name of their source.

        A source without a complete run is missing. Documents and scans have no sweeps.
        """
        found = {}
        for source in (ADZUNA, workingnomads.SOURCE):
            query = {"state": COMPLETE, **_of_source(source)}
            run = self.runs.find_one(query, sort=[("number", DESCENDING)])
            if run:
                found[source] = run["_id"]
        return found

    def has_ad(self, key: str) -> bool:
        return self.ads.count_documents({"_id": key}, limit=1) > 0

    def correct_ad(
        self,
        key: str,
        run_id: str,
        page_id: Any,
        fields: dict[str, Any],
        at: datetime,
        read: dict[str, Any] | None = None,
        fill_only: tuple[str, ...] = (),
    ) -> bool:
        """Gives a stored ad the values a reread found. True when one of them differs.

        It isn't a sighting. The runs that saw the ad and their count stay as they are.
        """
        existing = self.ads.find_one({"_id": key})
        fields, read = _keep_stored(existing, fields, read, fill_only)
        changed = changed_fields(existing, fields)
        if not changed:
            return False
        entry = {"run": run_id, "raw_page": page_id, "at": at, **(read or {}), "changed": changed}
        self.ads.update_one({"_id": key}, {"$set": fields, "$push": {"trail.rereads": entry}})
        return True

    def note_added(
        self, key: str, run_id: str, page_id: Any, at: datetime, read: dict[str, Any] | None
    ) -> None:
        """Notes in an ad's trail that a reread added it."""
        entry = {"run": run_id, "raw_page": page_id, "at": at, **(read or {}), "added": True}
        self.ads.update_one({"_id": key}, {"$push": {"trail.rereads": entry}})

    def job_page_ids(self, source: str) -> dict[str, list[Any]]:
        """The stored pages of each job. The oldest comes first."""
        found = self.pages.find({"source": source, "kind": "job"}, {"request.url": True})
        return _grouped((page["request"]["url"], page["_id"]) for page in found.sort("fetched_at"))

    def file_ids(self, source: str) -> dict[str, list[Any]]:
        """The stored readings of each file name but the unreadable ones. The oldest comes first."""
        found = self.files.find({"source": source, "unreadable": False}, {"name": True})
        return _grouped((file["name"], file["_id"]) for file in found.sort("read_at"))

    def page(self, page_id: Any) -> dict[str, Any]:
        return self.pages.find_one({"_id": page_id})

    def file(self, file_id: Any) -> dict[str, Any]:
        return self.files.find_one({"_id": file_id})

    def record_ads(
        self,
        run_id: str,
        page_id: Any,
        sha: str,
        request: dict[str, Any],
        results: list[dict[str, Any]],
        at: datetime,
    ) -> dict[str, int]:
        """Adds each Adzuna ad on a page. An ad already stored gets a sighting instead."""
        counts = {"new": 0, "seen_again": 0}
        for result in results:
            fields = ad_from_adzuna(result, request["country"], request["category"])
            counts[self.record_ad(run_id, page_id, sha, request, fields, at)] += 1
        return counts

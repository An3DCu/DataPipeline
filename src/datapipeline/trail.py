"""The trail an ad keeps.

It holds every sighting. The cleaning stage adds its steps and merged copies.
"""

import hashlib
from datetime import datetime
from typing import Any

from datapipeline.schema import SOURCE


def page_sha256(body: bytes) -> str:
    """The hash of a page as it was received."""
    return hashlib.sha256(body).hexdigest()


def sighting(
    run: str,
    raw_page: Any,
    page_sha256: str,
    request: dict[str, Any],
    at: datetime,
    changed: dict[str, Any] | None = None,
    read: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One time an ad was seen. `changed` holds the old value of each field that moved.

    `read` says how the page was read. Only sources with two ways to read one pass it.
    """
    return {
        "run": run,
        "raw_page": raw_page,
        "page_sha256": page_sha256,
        "request": dict(request),
        "at": at,
        "changed": dict(changed or {}),
        **(read or {}),
    }


def new_trail(first: dict[str, Any], source: str = SOURCE) -> dict[str, Any]:
    """A trail that starts with its first sighting.

    The cleaning stage fills steps and merged_from.
    """
    return {"source": source, "sightings": [first], "steps": [], "merged_from": []}

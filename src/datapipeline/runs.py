"""Run ids and the states a run moves through."""

import re

RUNNING = "running"
PARTIAL = "partial"
COMPLETE = "complete"
STATES = (RUNNING, PARTIAL, COMPLETE)

_RUN_ID = re.compile(r"^r(\d{4,})$")


def next_run_id(last: str | None) -> str:
    """The id after `last`. The first run is r0001."""
    if last is None:
        return "r0001"
    match = _RUN_ID.match(last)
    if not match:
        raise ValueError(f"{last!r} isn't a run id.")
    return f"r{int(match.group(1)) + 1:04d}"

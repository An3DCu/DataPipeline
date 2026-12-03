"""The page hash, the trail's sightings and the run ids."""

from datetime import UTC, datetime

import pytest

from datapipeline.runs import next_run_id
from datapipeline.trail import new_trail, page_sha256, sighting

AT = datetime(2026, 12, 3, 10, 41, 7, tzinfo=UTC)
REQUEST = {"country": "de", "category": "it-jobs", "page": 4}


def test_page_hash_matches_the_published_sha256_of_abc():
    # The test vector from FIPS 180-2 for the message "abc".
    assert page_sha256(b"abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_a_sighting_holds_its_run_page_hash_request_and_time():
    s = sighting("r0003", "page-1", "ab12", REQUEST, AT)
    assert s == {
        "run": "r0003",
        "raw_page": "page-1",
        "page_sha256": "ab12",
        "request": REQUEST,
        "at": AT,
        "changed": {},
    }


def test_a_sighting_copies_its_request():
    request = dict(REQUEST)
    s = sighting("r0003", "page-1", "ab12", request, AT)
    request["page"] = 5
    assert s["request"]["page"] == 4


def test_a_new_trail_starts_with_one_sighting_and_empty_room_for_later_rounds():
    first = sighting("r0001", "page-1", "ab12", REQUEST, AT)
    assert new_trail(first) == {
        "source": "adzuna",
        "sightings": [first],
        "steps": [],
        "merged_from": [],
    }


@pytest.mark.parametrize(
    ("last", "expected"),
    [(None, "r0001"), ("r0001", "r0002"), ("r0099", "r0100"), ("r9999", "r10000")],
)
def test_run_ids_count_up(last, expected):
    assert next_run_id(last) == expected


def test_a_run_id_must_look_like_one():
    with pytest.raises(ValueError):
        next_run_id("run-1")

"""Months in UTC and what the month's calls still allow."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from datapipeline.budget import calls_left, fits, month_start, next_month_start

CET = timezone(timedelta(hours=1))


def test_the_last_second_of_a_month_stays_in_it():
    at = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
    assert month_start(at) == datetime(2026, 12, 1, tzinfo=UTC)


def test_midnight_utc_starts_the_next_month():
    at = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    assert month_start(at) == datetime(2027, 1, 1, tzinfo=UTC)


def test_a_time_in_another_zone_counts_by_its_utc_month():
    # 00:30 on 1 January in Berlin is 23:30 on 31 December in UTC.
    at = datetime(2027, 1, 1, 0, 30, tzinfo=CET)
    assert month_start(at) == datetime(2026, 12, 1, tzinfo=UTC)


def test_december_is_followed_by_january():
    at = datetime(2026, 12, 15, tzinfo=UTC)
    assert next_month_start(at) == datetime(2027, 1, 1, tzinfo=UTC)


def test_january_is_followed_by_february():
    at = datetime(2027, 1, 31, 12, 0, tzinfo=UTC)
    assert next_month_start(at) == datetime(2027, 2, 1, tzinfo=UTC)


def test_a_time_without_a_zone_is_refused():
    with pytest.raises(ValueError, match="time zone"):
        month_start(datetime(2026, 12, 15))


def test_two_sweeps_leave_508_of_1500():
    assert calls_left(992, 1500) == 508


def test_calls_left_never_drops_below_zero():
    assert calls_left(1525, 1500) == 0


def test_a_sweep_fits_when_the_month_has_room():
    assert fits(496, 992, 1500)


def test_a_sweep_one_call_too_big_does_not_fit():
    # 1500 - 1005 leaves 495 calls for a sweep of 496.
    assert not fits(496, 1005, 1500)


def test_the_last_call_of_the_month_fits_and_the_next_does_not():
    assert fits(1, 1499, 1500)
    assert not fits(1, 1500, 1500)

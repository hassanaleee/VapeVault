"""Local timezone and UTC conversion helpers."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone


def local_day_bounds_utc(target_date: date | None = None) -> tuple[datetime, datetime]:
    """Return (start_utc_naive, end_utc_naive) covering a local calendar date."""
    day = target_date or datetime.now().astimezone().date()
    local_tz = datetime.now().astimezone().tzinfo
    start_local = datetime.combine(day, time.min, tzinfo=local_tz)
    end_local = datetime.combine(day + timedelta(days=1), time.min, tzinfo=local_tz)
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)
    return start_utc, end_utc


def local_range_bounds_utc(start_date: date, end_date: date) -> tuple[datetime, datetime]:
    """Return (start_utc_naive, end_utc_naive) inclusive of both local calendar dates."""
    local_tz = datetime.now().astimezone().tzinfo
    start_local = datetime.combine(start_date, time.min, tzinfo=local_tz)
    end_local = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=local_tz)
    return (
        start_local.astimezone(timezone.utc).replace(tzinfo=None),
        end_local.astimezone(timezone.utc).replace(tzinfo=None),
    )


def utc_naive_to_local(dt: datetime) -> datetime:
    """Convert a naive UTC datetime from the database into local aware datetime."""
    return dt.replace(tzinfo=timezone.utc).astimezone()

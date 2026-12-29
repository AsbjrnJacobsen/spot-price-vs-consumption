"""Danish local time <-> UTC.

All series are keyed on the UTC start of the hour. UTC has no missing or repeated
hours, so daylight saving time only has to be handled when data is read (here) and
when a local clock hour is needed (tariff band, season, charts).
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import DataError

DK = ZoneInfo("Europe/Copenhagen")
HOUR = timedelta(hours=1)


def to_local(utc: datetime) -> datetime:
    return utc.astimezone(DK)


def _clock(utc: datetime) -> datetime:
    return to_local(utc).replace(tzinfo=None, fold=0)


def local_hour_to_utc(start: datetime, end: datetime) -> datetime:
    """UTC start of the hour that a Danish wall clock shows as start -> end.

    The end time is what separates the two 02:00 hours in October: the first one is
    exported as 02:00 -> 02:00, the second as 02:00 -> 03:00. In March 01:00 -> 03:00
    is one hour, and 02:00 does not exist.
    """
    candidates = {start.replace(tzinfo=DK, fold=fold).astimezone(timezone.utc) for fold in (0, 1)}
    matches = [u for u in candidates if _clock(u) == start and _clock(u + HOUR) == end]
    if start.minute or len(matches) != 1:
        raise DataError(f"{start:%Y-%m-%d %H:%M} -> {end:%Y-%m-%d %H:%M} is not one whole clock hour in Danish time")
    return matches[0]


def local_midnight(day: date) -> datetime:
    return datetime.combine(day, time(0), DK).astimezone(timezone.utc)


def hours_between(start: datetime, end: datetime) -> list[datetime]:
    """Every UTC hour in [start, end)."""
    return [start + i * HOUR for i in range(int((end - start) / HOUR))]

"""Read hourly consumption from the Danish CSV export format."""
import csv
import re
from datetime import datetime
from pathlib import Path

from . import DataError
from .timeaxis import HOUR, hours_between, local_hour_to_utc

COLUMNS = ("Fradato", "Tildato", "Forbrug i kWh")


def load_consumption(path: str | Path) -> dict[datetime, float | None]:
    """Return {UTC hour: kWh}. An empty value becomes None: a missing reading, not zero."""
    try:
        return _read(path)
    except UnicodeDecodeError as e:
        raise DataError(f"{path}: not a UTF-8 file. In Excel, save it as 'CSV UTF-8'.") from e


def _read(path: str | Path) -> dict[datetime, float | None]:
    result: dict[datetime, float | None] = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter=";")
        if missing := [c for c in COLUMNS if c not in (reader.fieldnames or [])]:
            raise DataError(f"{path}: missing column(s): {', '.join(missing)}")
        if twice := [c for c in COLUMNS if reader.fieldnames.count(c) > 1]:
            raise DataError(f"{path}, line 1: column(s) that appear more than once: {', '.join(twice)}")
        for row in reader:
            try:
                # DictReader puts extra fields under None and fills missing ones with None.
                if None in row or None in row.values():
                    raise DataError(f"expected {len(reader.fieldnames)} fields, as in the header")
                start, end = (_timestamp(row[c]) for c in COLUMNS[:2])
                hour, value = local_hour_to_utc(start, end), (row[COLUMNS[2]] or "").strip()
                if value and not re.fullmatch(r"\d+(,\d+)?", value):
                    raise DataError(f"expected a number with decimal comma, got {value!r}")
                if hour in result:
                    raise DataError(f"{start:%Y-%m-%d %H:%M} appears more than once")
            except ValueError as e:
                raise DataError(f"{path}, line {reader.line_num}: {e}") from e
            result[hour] = float(value.replace(",", ".")) if value else None
    if all(v is None for v in result.values()):
        raise DataError(f"{path}: no consumption values")
    return result


def missing_hours(consumption: dict[datetime, float | None]) -> list[datetime]:
    """Hours without a reading, from the first to the last row."""
    return [h for h in hours_between(min(consumption), max(consumption) + HOUR) if consumption.get(h) is None]


def _timestamp(cell: str | None) -> datetime:
    # Cells look like ="31-01-2030 13:00", which keeps Excel from reformatting them.
    return datetime.strptime((cell or "").strip().strip('="'), "%d-%m-%Y %H:%M")

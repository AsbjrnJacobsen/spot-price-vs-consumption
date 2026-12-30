"""Day-ahead prices from Energi Data Service (Energinet), dataset DayAheadPrices.

The dataset starts on 2025-10-01 and has one price per quarter-hour. Consumption is
hourly, so the four quarter-hour prices are averaged before the two are matched. That
assumes even use within the hour, which makes every cost in this program an estimate.
"""
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import DataError
from .timeaxis import hours_between, local_midnight, to_local

API = "https://api.energidataservice.dk/dataset/DayAheadPrices"
FIRST_MONTH = date(2025, 10, 1)
QUARTERS = {0, 15, 30, 45}


def hourly_means(records: list[dict], area: str) -> dict[datetime, float]:
    """Average quarter-hour prices (DKK/MWh) to {UTC hour: DKK/kWh}, excl. VAT.

    An hour is only included if all four quarters have a price, so an incomplete hour
    ends up in the "no price" report instead of getting an average of what was there.
    """
    quarters: dict[datetime, dict[int, float]] = defaultdict(dict)
    for r in records:
        t, record_area, price = _parse(r)
        if record_area != area or price is None:
            continue
        if quarters[t.replace(minute=0)].setdefault(t.minute, price) != price:
            raise DataError(f"Two different {area} prices for {t:%Y-%m-%d %H:%M} UTC")
    return {h: sum(q.values()) / 4 for h, q in quarters.items() if set(q) == QUARTERS}


def load_records(path: str | Path) -> list[dict]:
    """Read a file in the API's own JSON format."""
    return _records(Path(path).read_bytes(), str(path))


def fetch_records(first: date, last: date, area: str, cache: str | Path) -> list[dict]:
    """Get all calendar months touched by [first, last], from the cache where possible.

    Months that are not cached are fetched in one request, because the API answers 429
    (rate limit) to a second request within about a minute.
    """
    months, month = [], max(first.replace(day=1), FIRST_MONTH)
    while month <= last:
        months.append(month)
        month = _next_month(month)
    files = {m: Path(cache) / f"DayAheadPrices_{area}_{m:%Y-%m}.json" for m in months}
    missing = [m for m in months if not files[m].exists()]
    records = [r for m in months if m not in missing for r in load_records(files[m])]
    if not missing:
        return records

    by_month: dict[date, list[dict]] = defaultdict(list)
    for r in _download(missing[0], _next_month(missing[-1]), area):
        by_month[to_local(_parse(r)[0]).date().replace(day=1)].append(r)
    for m in missing:
        records += by_month[m]
        # Only complete months are cached. Otherwise a half month would be reused forever.
        hours = hours_between(local_midnight(m), local_midnight(_next_month(m)))
        if hourly_means(by_month[m], area).keys() >= set(hours):
            files[m].parent.mkdir(parents=True, exist_ok=True)
            # Under another name first, so an interrupted write is never mistaken for a cached month.
            part = files[m].with_suffix(".part")
            part.write_text(json.dumps({"records": by_month[m]}), "utf-8")
            part.replace(files[m])
    return records


def _records(body: bytes, source: str) -> list[dict]:
    try:
        records = json.loads(body)["records"]
    except (ValueError, KeyError, TypeError):
        records = None
    if not isinstance(records, list):
        raise DataError(f"{source} is not a JSON response from Energi Data Service")
    return records


def _parse(record: dict) -> tuple[datetime, str, float | None]:
    """(UTC time, price area, DKK/kWh)"""
    try:
        t, price = datetime.fromisoformat(record["TimeUTC"]), record["DayAheadPriceDKK"]
        if t.tzinfo or t.minute not in QUARTERS or t.second or t.microsecond:
            raise ValueError("TimeUTC must be a quarter-hour without a UTC offset")
        if price is not None and (type(price) not in (int, float) or not math.isfinite(price)):
            raise ValueError("DayAheadPriceDKK must be a finite number or null")
        return t.replace(tzinfo=timezone.utc), record["PriceArea"], None if price is None else price / 1000
    except (KeyError, TypeError, ValueError) as e:
        raise DataError(f"Not a DayAheadPrices record: {str(record)[:100]}") from e


def _next_month(month: date) -> date:
    return (month + timedelta(days=32)).replace(day=1)


def _download(start: date, end: date, area: str) -> list[dict]:
    # The API reads start/end as Danish time and end is exclusive.
    query = urllib.parse.urlencode({
        "start": start.isoformat(), "end": end.isoformat(), "limit": 0,
        "filter": json.dumps({"PriceArea": [area]}),
        "columns": "TimeUTC,PriceArea,DayAheadPriceDKK", "sort": "TimeUTC asc",
    })
    request = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": "spotcost"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return _records(response.read(), "The answer")
    except urllib.error.HTTPError as e:
        hint = f" (rate limit, Retry-After: {e.headers.get('Retry-After', 'not given')})" if e.code == 429 else ""
        raise DataError(f"Energi Data Service answered HTTP {e.code}{hint}") from e
    except urllib.error.URLError as e:
        raise DataError(f"Energi Data Service could not be reached: {e.reason}") from e

"""The calculations. Pure functions: no files, no network, no printing."""
import calendar
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from statistics import mean

from . import DataError
from .config import Config, Contract, FlexibleLoad
from .timeaxis import DK, HOUR, hours_between, local_midnight, to_local

TOLERANCE = 1e-9  # 0.9 kWh at 0.3 kW is 3 hours, although 0.9 / 0.3 is slightly more than 3 in floating point


@dataclass(frozen=True)
class Hour:
    start: datetime  # UTC
    local: datetime
    kwh: float
    spot: float  # DKK/kWh excl. VAT


@dataclass(frozen=True)
class BandRow:
    season: str
    band: str
    kwh: float
    mean_price: float  # every hour counts the same
    paid_price: float | None  # weighted by consumption; None if nothing was used


@dataclass(frozen=True)
class ShiftResult:
    days: int
    skipped_days: int  # a needed price is missing
    short_days: int  # the load does not fit between arrival and the end of the night window
    unmanaged: float  # DKK incl. VAT for all days
    timer: float
    cheapest: float


def match(consumption: dict[datetime, float | None], spot: dict[datetime, float]) -> tuple[list[Hour], list[datetime]]:
    """Join on the UTC hour. Returns the priced hours and the hours with a reading but no price."""
    read = {h: kwh for h, kwh in sorted(consumption.items()) if kwh is not None}
    priced = [Hour(h, to_local(h), kwh, spot[h]) for h, kwh in read.items() if h in spot]
    if not priced:
        raise DataError(f"None of the {len(read)} hours with a reading has a price. Do the periods overlap?")
    return priced, [h for h in read if h not in spot]


def spot_averages(hours: list[Hour]) -> tuple[float | None, float]:
    """(consumption-weighted, simple) average spot price, DKK/kWh excl. VAT. Without consumption, weighted is None."""
    total = sum(h.kwh for h in hours)
    return sum(h.kwh * h.spot for h in hours) / total if total else None, mean(h.spot for h in hours)


def contract_cost(hours: list[Hour], cfg: Config, contract: Contract, period: list[datetime]) -> float:
    """DKK incl. VAT. The fee follows the period (every UTC hour in it), in proportion to the calendar
    month. It is owed for hours without a reading or a price too, so gaps do not make it smaller."""
    energy = sum(h.kwh * cfg.unit_price(h.spot, h.local, contract) for h in hours)
    months = sum(n / _hours_in_month(*ym) for ym, n in Counter((t.year, t.month) for t in map(to_local, period)).items())
    return energy + months * contract.monthly_fee * (1 + cfg.vat)


def _hours_in_month(year: int, month: int) -> int:
    first = date(year, month, 1)
    following = first + timedelta(days=calendar.monthrange(year, month)[1])
    return len(hours_between(local_midnight(first), local_midnight(following)))


def by_band_and_season(hours: list[Hour], cfg: Config, contract: Contract) -> list[BandRow]:
    groups: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    for h in hours:
        key = cfg.season(h.local), cfg.band(h.local).name
        groups[key].append((h.kwh, cfg.unit_price(h.spot, h.local, contract)))
    rows = []
    for season in ("winter", "summer"):
        for band in cfg.bands:
            if group := groups.get((season, band.name)):
                kwh = sum(k for k, _ in group)
                paid = sum(k * p for k, p in group) / kwh if kwh else None
                rows.append(BandRow(season, band.name, kwh, mean(p for _, p in group), paid))
    return rows


def shift_load(spot: dict[datetime, float], cfg: Config, contract: Contract, period: list[datetime]) -> ShiftResult:
    """Price one daily charge in three ways: on arrival, on a timer, in the cheapest night hours.

    Tariffs are included when hours are ranked. Only days whose charging hours all lie in the period
    count. Of those, days where a needed price is missing or the night is too short are left out of
    all three, so the totals cover the same days. With no complete day, days is 0.
    """
    load = cfg.flexible_load
    price = {h: cfg.unit_price(s, to_local(h), contract) for h, s in spot.items()}
    totals, days, skipped, short = [0.0, 0.0, 0.0], 0, 0, 0
    day, last = to_local(period[0]).date(), to_local(period[-1]).date()
    while day <= last:
        arrival, night = _charging_hours(day, load)
        day += timedelta(days=1)
        if min(arrival + night) < period[0] or max(arrival + night) > period[-1]:
            continue  # the period starts or ends in the middle of this one
        if len(night) < len(arrival):
            short += 1
            continue
        if any(h not in price for h in arrival + night):
            skipped += 1
            continue
        days += 1
        for i, order in enumerate((arrival, night, sorted(night, key=price.__getitem__))):
            totals[i] += _fill(order, load, price)
    return ShiftResult(days, skipped, short, *totals)


def _charging_hours(day: date, load: FlexibleLoad) -> tuple[list[datetime], list[datetime]]:
    # Clock changes: 02:00 in March does not exist and becomes 03:00. 02:00 in October is the first of the two.
    def at(d, hour):
        return datetime.combine(d, time(hour), DK).astimezone(timezone.utc)

    start, end = load.night_window
    next_day = day + timedelta(days=1)
    # [22, 6] crosses midnight. With arrival at 17, [18, 23] is the same evening and [0, 6] the next morning.
    crosses_midnight = start > end
    start_day = day if crosses_midnight or end > load.unmanaged_start else next_day
    night = hours_between(at(start_day, start), at(next_day if crosses_midnight else start_day, end))
    arrival = at(day, load.unmanaged_start)
    # With arrival at 23 and the window [22, 6], the car is not home yet at 22.
    return hours_between(arrival, arrival + _hours_needed(load) * HOUR), [h for h in night if h >= arrival]


def _hours_needed(load: FlexibleLoad) -> int:
    return math.ceil(load.kwh_per_day / load.max_kw - TOLERANCE)


def _fill(order: list[datetime], load: FlexibleLoad, price: dict[datetime, float]) -> float:
    """Charge at full power hour by hour in the given order until the car is full. The hours must be enough."""
    left, cost = load.kwh_per_day, 0.0
    for h in order:
        kwh = min(left, load.max_kw)
        cost += kwh * price[h]
        left -= kwh
    return cost

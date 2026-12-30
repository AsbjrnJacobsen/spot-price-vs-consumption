"""Tariffs, contracts and flexible load, read from a TOML file."""
import math
import tomllib
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path

from . import DataError


class Checked:
    """Reject text, nan and other values that a calculation would trip over later."""

    def __post_init__(self):
        for f in fields(self):
            value = getattr(self, f.name)
            if f.type is float and not (type(value) in (int, float) and math.isfinite(value)):
                raise DataError(f"{f.name} must be a number, got {value!r}")


@dataclass(frozen=True)
class Band(Checked):
    name: str
    start: int
    end: int
    winter: float
    summer: float


@dataclass(frozen=True)
class Contract(Checked):
    name: str
    markup_per_kwh: float
    monthly_fee: float


@dataclass(frozen=True)
class FlexibleLoad(Checked):
    kwh_per_day: float
    max_kw: float
    unmanaged_start: int
    night_window: tuple[int, int]

    def __post_init__(self):
        super().__post_init__()
        if self.kwh_per_day <= 0 or self.max_kw <= 0:
            raise DataError("kwh_per_day and max_kw must be above zero")
        if any(type(h) is not int or h not in range(24) for h in (self.unmanaged_start, *self.night_window)):
            raise DataError("unmanaged_start and night_window must be whole hours from 0 to 23")


@dataclass(frozen=True)
class Config(Checked):
    example: bool
    vat: float
    other_per_kwh: float
    winter_months: frozenset[int]
    bands: tuple[Band, ...]
    contracts: tuple[Contract, ...]
    flexible_load: FlexibleLoad

    def __post_init__(self):
        super().__post_init__()
        covered = sorted(h for b in self.bands for h in range(b.start, b.end))
        if covered != list(range(24)):
            raise DataError("The tariff bands must cover all 24 hours exactly once")
        if len({b.name for b in self.bands}) < len(self.bands):
            raise DataError("Two tariff bands have the same name")
        if not self.winter_months <= set(range(1, 13)):
            raise DataError("winter_months must be month numbers from 1 to 12")
        if not self.contracts:
            raise DataError("The config needs at least one [[contract]]")

    def season(self, local: datetime) -> str:
        return "winter" if local.month in self.winter_months else "summer"

    def band(self, local: datetime) -> Band:
        return next(b for b in self.bands if b.start <= local.hour < b.end)

    def unit_price(self, spot: float, local: datetime, contract: Contract) -> float:
        """DKK per kWh incl. VAT, without the monthly fee."""
        tariff = getattr(self.band(local), self.season(local))
        return (spot + contract.markup_per_kwh + tariff + self.other_per_kwh) * (1 + self.vat)


def load_config(path: str | Path) -> Config:
    try:
        raw = tomllib.loads(Path(path).read_text("utf-8"))
        load = raw["flexible_load"]
        return Config(
            example=raw.get("example", False),
            vat=raw["vat"],
            other_per_kwh=raw["other_per_kwh"],
            winter_months=frozenset(raw["winter_months"]),
            bands=tuple(Band(b["name"], *_hours(b, "hours"), b["winter"], b["summer"]) for b in raw["band"]),
            contracts=tuple(Contract(**c) for c in raw["contract"]),
            flexible_load=FlexibleLoad(**{**load, "night_window": _hours(load, "night_window")}),
        )
    except (KeyError, TypeError, ValueError) as e:  # DataError and TOML syntax errors are ValueErrors
        raise DataError(f"{path}: missing or wrong setting: {e}") from e


def _hours(table: dict, key: str) -> tuple[int, int]:
    pair = table[key]
    if not (isinstance(pair, list) and len(pair) == 2 and all(type(h) is int for h in pair)):
        raise DataError(f"{key} must be two whole hours such as [22, 6], got {pair!r}")
    return pair[0], pair[1]

from datetime import datetime, timezone

from spotcost.config import Band, Config, Contract, FlexibleLoad


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def record(time_utc: str, dkk_per_mwh: float | None, area: str = "DK1") -> dict:
    return {"TimeUTC": time_utc, "PriceArea": area, "DayAheadPriceDKK": dkk_per_mwh}


def make_config(**changes) -> Config:
    """Round numbers, so expected results can be worked out by hand."""
    settings = dict(
        example=False, vat=0.25, other_per_kwh=0.10, winter_months=frozenset({10, 11, 12, 1, 2, 3}),
        bands=(Band("night", 0, 6, 0.10, 0.10), Band("day", 6, 17, 0.30, 0.20),
               Band("peak", 17, 21, 0.90, 0.40), Band("evening", 21, 24, 0.30, 0.20)),
        contracts=(Contract("A", 0.10, 0.0), Contract("B", 0.0, 40.0)),
        flexible_load=FlexibleLoad(kwh_per_day=5, max_kw=2, unmanaged_start=17, night_window=(22, 6)),
    )
    return Config(**{**settings, **changes})

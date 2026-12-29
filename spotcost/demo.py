"""Invented consumption and invented prices for one year, from a fixed seed.

The year is 2030, so the files cannot be mistaken for real measurements or real market
prices. They are written in the same formats as the real files and read by the same code.
A few values are left out on purpose, to show how gaps are reported.
"""
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

from .timeaxis import HOUR, hours_between, local_midnight, to_local

SEED = 7
MISSING_READINGS = range(1000, 1003)  # three hours in February
MISSING_QUARTERS = (20000, 20001)  # two quarter-hours in the same hour in July


def write_demo_files(folder: str | Path) -> tuple[Path, Path]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    hours = hours_between(local_midnight(date(2030, 1, 1)), local_midnight(date(2031, 1, 1)))

    rows, records, wind = ['"Fradato";"Tildato";"Forbrug i kWh"'], [], 0.0
    for i, hour in enumerate(hours):
        local = to_local(hour)
        cold = (1 + math.cos(2 * math.pi * (local.timetuple().tm_yday - 15) / 365)) / 2  # 1 in January, 0 in July
        if i not in MISSING_READINGS:
            kwh = 0.1 + 0.1 * cold + _bump(local.hour, 7, 0.2) + _bump(local.hour, 18, 0.5)
            cells = [f'"=""{to_local(t):%d-%m-%Y %H:%M}"""' for t in (hour, hour + HOUR)]
            rows.append(";".join(cells) + f';"{kwh * rng.uniform(0.6, 1.4):.3f}"'.replace(".", ","))
        wind = 0.97 * wind + rng.gauss(0, 45)  # slow swings that last for days
        level = 480 + 220 * cold + wind + _bump(local.hour, 8, 160) + _bump(local.hour, 19, 380)
        level -= _bump(local.hour, 13, 420) * (1 - cold)  # sun in summer
        for quarter in range(4):
            if 4 * i + quarter not in MISSING_QUARTERS:
                records.append({
                    "TimeUTC": (hour + timedelta(minutes=15 * quarter)).strftime("%Y-%m-%dT%H:%M:%S"),
                    "PriceArea": "DK1",
                    "DayAheadPriceDKK": round(level + rng.gauss(0, 25), 2),
                })

    consumption, prices = folder / "demo_consumption.csv", folder / "demo_prices.json"
    consumption.write_text("\n".join(rows) + "\n", "utf-8-sig")
    prices.write_text(json.dumps({"note": "Invented prices, not market data", "records": records}), "utf-8")
    return consumption, prices


def _bump(hour: int, centre: int, height: float) -> float:
    return height * math.exp(-((hour - centre) ** 2) / 6)

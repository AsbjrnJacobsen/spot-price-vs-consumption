"""Command line: `python -m spotcost demo` or `python -m spotcost analyse ...`."""
import argparse
import sys
from datetime import date, datetime
from pathlib import Path

from . import DataError, analysis
from .chart import save_chart
from .config import Config, load_config
from .consumption import load_consumption, missing_hours
from .demo import write_demo_files
from .prices import fetch_records, hourly_means, load_records
from .timeaxis import HOUR, hours_between, local_midnight, to_local

EXAMPLE_CONFIG = Path(__file__).with_name("config.example.toml")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        out = Path(args.out)
        if args.command == "demo":
            consumption_file, price_file = write_demo_files(out)
            print("DEMO: consumption, prices and tariffs are all invented.\n")
            consumption, cfg = load_consumption(consumption_file), load_config(EXAMPLE_CONFIG)
            records, area, note = load_records(price_file), "DK1", " (invented data)"
        else:
            cfg = load_config(args.config)
            consumption = _within(load_consumption(args.consumption), args.start, args.end)
            area, note = args.area, " (example tariffs)" if cfg.example else ""
            if cfg.example:
                print("WARNING: the config still says example = true, so its prices are invented.\n")
            if args.prices:
                records = load_records(args.prices)
            else:
                first, last = (to_local(f(consumption)).date() for f in (min, max))
                records = fetch_records(first, last, area, args.cache)
        first, last = min(consumption), max(consumption)
        spot = {h: p for h, p in hourly_means(records, area).items() if first <= h <= last}
        _report(consumption, spot, cfg, out / "price_by_hour.png", note)
    except (DataError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


def _report(consumption: dict[datetime, float | None], spot: dict[datetime, float], cfg: Config, chart: Path, note: str):
    hours, unpriced = analysis.match(consumption, spot)
    period = hours_between(min(consumption), max(consumption) + HOUR)
    contract = cfg.contracts[0]

    print(f"Period: {to_local(period[0]):%Y-%m-%d} to {to_local(period[-1]):%Y-%m-%d}, {len(hours)} hours with a price")
    _print_hours("Hours missing in the consumption file", missing_hours(consumption))
    _print_hours("Consumption hours left out because a price is missing", unpriced)

    weighted, simple = analysis.spot_averages(hours)
    print("\nSpot price, DKK/kWh excl. VAT")
    print(f"  simple average                {simple:7.3f}")
    shown = "not available, nothing was used" if weighted is None else f"{weighted:7.3f}  ({weighted - simple:+.3f})"
    print(f"  weighted by consumption       {shown}")

    total = sum(h.kwh for h in hours)
    print(f"\nEstimated cost for {total:.0f} kWh, DKK incl. VAT, tariffs and monthly fee")
    for c in cfg.contracts:
        cost = analysis.contract_cost(hours, cfg, c, period)
        print(f"  {c.name:<38}{cost:9.0f}  ({f'{cost / total:.2f}' if total else 'not available'} per kWh)")

    print(f"\nPrice by season and time of day, DKK/kWh incl. VAT ({contract.name})")
    print(f"  {'':<18}{'kWh':>8}{'average':>10}{'paid':>8}")
    for r in analysis.by_band_and_season(hours, cfg, contract):
        paid = "-" if r.paid_price is None else f"{r.paid_price:.2f}"
        print(f"  {r.season + ' ' + r.band:<18}{r.kwh:8.0f}{r.mean_price:10.2f}{paid:>8}")

    load, s = cfg.flexible_load, analysis.shift_load(spot, cfg, contract, period)
    window = "{:02d}-{:02d}".format(*load.night_window)
    short = f"; {s.short_days} left out, night too short for the load" if s.short_days else ""
    print(f"\nMoving a {load.kwh_per_day:g} kWh daily load, {s.days} days ({s.skipped_days} skipped, price missing{short}), DKK incl. VAT")
    if not s.days:
        print("  not calculated: " + ("the nights are too short for the load, or lack a price" if s.short_days
                                      else "no complete day and night with prices"))
    for label, cost in () if not s.days else ((f"starts at {load.unmanaged_start}:00", s.unmanaged),
                        (f"timer, first hours of {window}", s.timer),
                        (f"cheapest hours of {window}", s.cheapest)):
        print(f"  {label:<38}{cost:9.0f}  (saves {s.unmanaged - cost:.0f})")

    chart.parent.mkdir(parents=True, exist_ok=True)
    save_chart(hours, cfg, contract, chart, note)
    print(f"\nChart: {chart}")


def _print_hours(label: str, hours: list[datetime], limit: int = 3) -> None:
    shown = ", ".join(f"{to_local(h):%Y-%m-%d %H:%M%z}" for h in hours[:limit])
    print(f"{label}: {len(hours)}" + (f" ({shown}{', ...' if len(hours) > limit else ''})" if hours else ""))


def _within(consumption: dict[datetime, float | None], start: date | None, end: date | None) -> dict[datetime, float | None]:
    # Every hour the file spans, so a row missing at the edge of the chosen period still counts as a gap.
    first, last = min(consumption), max(consumption) + HOUR
    if start:
        first = max(first, local_midnight(start))
    if end:
        last = min(last, local_midnight(end))
    kept = {h: consumption.get(h) for h in hours_between(first, last)}
    if all(v is None for v in kept.values()):
        raise DataError("No consumption between --from and --to")
    return kept


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="spotcost", description="Match hourly consumption with day-ahead prices")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="run on one year of invented data")
    demo.add_argument("--out", default="output/demo")
    a = commands.add_parser("analyse", help="run on your own consumption file")
    a.add_argument("--consumption", required=True, help="CSV export: Fradato;Tildato;Forbrug i kWh")
    a.add_argument("--config", required=True, help="your own copy of config.example.toml")
    a.add_argument("--prices", help="saved DayAheadPrices JSON; without it, prices are fetched")
    a.add_argument("--area", default="DK1", choices=["DK1", "DK2"], help="west or east of the Great Belt")
    a.add_argument("--from", dest="start", type=date.fromisoformat, metavar="YYYY-MM-DD")
    a.add_argument("--to", dest="end", type=date.fromisoformat, metavar="YYYY-MM-DD", help="not included")
    a.add_argument("--cache", default="data/cache")
    a.add_argument("--out", default="output")
    return parser

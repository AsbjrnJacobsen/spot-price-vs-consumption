import json
from datetime import date

import pytest
from helpers import record, utc

from spotcost import DataError, prices
from spotcost.cli import EXAMPLE_CONFIG, _print_hours, _within, main
from spotcost.config import load_config
from spotcost.demo import write_demo_files
from spotcost.timeaxis import HOUR, hours_between, local_midnight, to_local


def test_demo_runs_offline_and_reports_its_planted_gaps(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(prices.urllib.request, "urlopen", lambda *a, **k: pytest.fail("the demo used the network"))
    assert main(["demo", "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    # 8760 hours in 2030, minus 3 missing readings, minus 1 hour without a complete price
    assert "8756 hours with a price" in out
    assert "missing in the consumption file: 3 (" in out
    assert "a price is missing: 1 (" in out
    assert "all invented" in out
    assert (tmp_path / "price_by_hour.png").stat().st_size > 10_000


def test_demo_data_is_the_same_every_time(tmp_path):
    a, b = write_demo_files(tmp_path / "a"), write_demo_files(tmp_path / "b")
    assert [p.read_bytes() for p in a] == [p.read_bytes() for p in b]


def test_analyse_a_small_file_by_hand(tmp_path, capsys):
    # 10 June 2026 at 10:00 and 11:00 local = 08:00 and 09:00 UTC. The range leaves out the row on 11 June.
    (tmp_path / "c.csv").write_text(
        'Fradato;Tildato;Forbrug i kWh\n="10-06-2026 10:00";="10-06-2026 11:00";1,0\n'
        '="10-06-2026 11:00";="10-06-2026 12:00";3,0\n="11-06-2026 11:00";="11-06-2026 12:00";9,0\n', "utf-8")
    days = [record(f"2026-06-10T{h:02}:{m}:00", 200 if h == 8 else 600) for h in range(24) for m in ("00", "15", "30", "45")]
    (tmp_path / "p.json").write_text(json.dumps({"records": days}))
    code = main(["analyse", "--consumption", str(tmp_path / "c.csv"), "--prices", str(tmp_path / "p.json"),
                 "--config", str(EXAMPLE_CONFIG), "--to", "2026-06-11", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "WARNING" in out and "2 hours with a price" in out
    assert "0.400" in out and "0.500  (+0.100)" in out
    # Example A: (4 kWh * 0.5 weighted spot + 4 * (0.12 markup + 0.22 tariff + 0.55 other)) * 1.25 = 6.95 -> 1.74 per kWh
    assert "(1.74 per kWh)" in out
    # Two hours are too few for the load shifting, and the report says so instead of failing.
    assert "not calculated: no complete day" in out


def test_a_month_without_consumption_still_costs_the_monthly_fee(tmp_path, capsys):
    # November 2025, 0 kWh in every hour. Fees incl. 25 % VAT: A 0, B 20 * 1.25 = 25, C 45 * 1.25 = 56.25
    month = hours_between(local_midnight(date(2025, 11, 1)), local_midnight(date(2025, 12, 1)))
    rows = [f'="{to_local(h):%d-%m-%Y %H:%M}";="{to_local(h + HOUR):%d-%m-%Y %H:%M}";0,0' for h in month]
    (tmp_path / "c.csv").write_text("\n".join(["Fradato;Tildato;Forbrug i kWh", *rows]), "utf-8")
    records = [record(f"{h:%Y-%m-%dT%H}:{m}:00", 500) for h in month for m in ("00", "15", "30", "45")]
    (tmp_path / "p.json").write_text(json.dumps({"records": records}))
    assert main(["analyse", "--consumption", str(tmp_path / "c.csv"), "--prices", str(tmp_path / "p.json"),
                 "--config", str(EXAMPLE_CONFIG), "--out", str(tmp_path)]) == 0
    lines = [" ".join(line.split()) for line in capsys.readouterr().out.splitlines()]
    assert "weighted by consumption not available, nothing was used" in lines
    assert "Example A: markup only 0 (not available per kWh)" in lines
    assert "Example B: small markup, small fee 25 (not available per kWh)" in lines
    assert "Example C: fee only 56 (not available per kWh)" in lines


def test_report_covers_the_whole_period_and_ends_with_a_chart(tmp_path, capsys):
    # Consumption for November and December, prices for December only, and a car that never gets full at night.
    period = hours_between(local_midnight(date(2025, 11, 1)), local_midnight(date(2026, 1, 1)))
    rows = [f'="{to_local(h):%d-%m-%Y %H:%M}";="{to_local(h + HOUR):%d-%m-%Y %H:%M}";1,0' for h in period]
    (tmp_path / "c.csv").write_text("\n".join(["Fradato;Tildato;Forbrug i kWh", *rows]), "utf-8")
    priced = [h for h in period if h >= local_midnight(date(2025, 12, 1))]
    records = [record(f"{h:%Y-%m-%dT%H}:{m}:00", 500) for h in priced for m in ("00", "15", "30", "45")]
    (tmp_path / "p.json").write_text(json.dumps({"records": records}))
    (tmp_path / "config.toml").write_text(EXAMPLE_CONFIG.read_text("utf-8").replace("max_kw = 3.6", "max_kw = 1"), "utf-8")
    code = main(["analyse", "--consumption", str(tmp_path / "c.csv"), "--prices", str(tmp_path / "p.json"),
                 "--config", str(tmp_path / "config.toml"), "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Period: 2025-11-01 to 2025-12-31, 744 hours with a price" in out  # 31 * 24
    assert "not calculated" in out and "too short" in out
    assert (tmp_path / "price_by_hour.png").exists()


def test_errors_are_short_and_give_exit_code_1(tmp_path, capsys):
    assert main(["analyse", "--consumption", str(tmp_path / "nope.csv"), "--config", str(EXAMPLE_CONFIG)]) == 1
    assert capsys.readouterr().err.startswith("Error:")


def test_example_config_is_marked_as_an_example():
    assert load_config(EXAMPLE_CONFIG).example is True


@pytest.mark.parametrize("old, new, named", [
    ("vat = 0.25", "", "vat"),
    ("vat = 0.25", "vat = 0,25", "line"),
    ("vat = 0.25", 'vat = "25 %"', "vat"),
    ("max_kw = 3.6", "max_kw = 0", "max_kw"),
    ("max_kw = 3.6", "max_kw = nan", "max_kw"),
    ("unmanaged_start = 17", "unmanaged_start = 17.0", "unmanaged_start"),
    ("[22, 6]", "[22]", "night_window"),
    ("[22, 6]", "[22, 25]", "night_window"),
    ("[10, 11, 12, 1, 2, 3]", "[10, 11, 12, 13]", "winter_months"),
])
def test_broken_config_is_named(tmp_path, old, new, named):
    text, path = EXAMPLE_CONFIG.read_text("utf-8"), tmp_path / "config.toml"
    assert old in text
    path.write_text(text.replace(old, new), "utf-8")
    with pytest.raises(DataError, match=f"config.toml: missing or wrong setting: .*{named}"):
        load_config(path)


def test_gaps_show_which_october_hour_is_missing(capsys):
    _print_hours("Missing", [utc("2025-10-26T00:00"), utc("2025-10-26T01:00")])
    assert capsys.readouterr().out == "Missing: 2 (2025-10-26 02:00+0200, 2025-10-26 02:00+0100)\n"


def test_a_gap_at_the_edge_of_the_chosen_period_is_still_a_gap(tmp_path, capsys):
    # The file covers 30 September to 2 November. The first and the last hour of October are not in it.
    hours = hours_between(local_midnight(date(2025, 9, 30)), local_midnight(date(2025, 11, 2)))
    october = [h for h in hours if to_local(h).month == 10]
    rows = [f'="{to_local(h):%d-%m-%Y %H:%M}";="{to_local(h + HOUR):%d-%m-%Y %H:%M}";1,0'
            for h in hours if h not in (october[0], october[-1])]
    (tmp_path / "c.csv").write_text("\n".join(["Fradato;Tildato;Forbrug i kWh", *rows]), "utf-8")
    records = [record(f"{h:%Y-%m-%dT%H}:{m}:00", 500) for h in hours for m in ("00", "15", "30", "45")]
    (tmp_path / "p.json").write_text(json.dumps({"records": records}))
    assert main(["analyse", "--consumption", str(tmp_path / "c.csv"), "--prices", str(tmp_path / "p.json"), "--config",
                 str(EXAMPLE_CONFIG), "--from", "2025-10-01", "--to", "2025-11-01", "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    # October has 31 * 24 + 1 = 745 hours.
    assert "743 hours with a price" in out
    assert "missing in the consumption file: 2 (2025-10-01 00:00+0200, 2025-10-31 23:00+0100)" in out


def test_a_wrong_year_outside_the_chosen_period_does_not_matter():
    # Counting every hour until the year 9026 would take gigabytes of memory.
    day = hours_between(local_midnight(date(2026, 1, 1)), local_midnight(date(2026, 1, 2)))
    consumption = {**{h: 1.0 for h in day}, local_midnight(date(9026, 1, 1)): 1.0}
    assert list(_within(consumption, date(2026, 1, 1), date(2026, 1, 2))) == day
    with pytest.raises(DataError, match="No consumption between"):
        _within(consumption, date(2027, 1, 1), date(2027, 1, 2))

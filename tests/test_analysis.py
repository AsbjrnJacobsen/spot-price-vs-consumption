"""Expected values are worked out by hand in the comments, with the round tariffs from helpers.py."""
from datetime import date

import pytest
from helpers import make_config, utc

from spotcost import DataError
from spotcost.analysis import _charging_hours, by_band_and_season, contract_cost, match, shift_load, spot_averages
from spotcost.chart import save_chart
from spotcost.config import Band, FlexibleLoad
from spotcost.timeaxis import HOUR, hours_between, local_midnight, to_local

CFG = make_config()
A, B = CFG.contracts


def test_hours_without_a_price_are_returned_not_dropped():
    hours, unpriced = match({utc("2026-01-05T10:00"): 1.0, utc("2026-01-05T11:00"): 2.0},
                            {utc("2026-01-05T10:00"): 0.5})
    assert [h.kwh for h in hours] == [1.0]
    assert unpriced == [utc("2026-01-05T11:00")]
    with pytest.raises(DataError, match="overlap"):
        match({utc("2026-01-05T10:00"): 1.0}, {})


def test_weighted_and_simple_average():
    hours, _ = match({utc("2026-01-05T10:00"): 1.0, utc("2026-01-05T11:00"): 3.0},
                     {utc("2026-01-05T10:00"): 0.2, utc("2026-01-05T11:00"): 0.6})
    # Weighted: (1*0.2 + 3*0.6) / 4 = 0.5. Simple: (0.2 + 0.6) / 2 = 0.4.
    assert spot_averages(hours) == (pytest.approx(0.5), pytest.approx(0.4))


def test_unit_price_uses_local_clock_and_season():
    # 17:00 UTC is 18:00 in January (winter peak): (0.5 + 0.1 + 0.9 + 0.1) * 1.25 = 2.00
    assert CFG.unit_price(0.5, to_local(utc("2026-01-05T17:00")), A) == pytest.approx(2.0)
    # 19:00 UTC is 21:00 in July (summer evening): (0.5 + 0.1 + 0.2 + 0.1) * 1.25 = 1.125
    assert CFG.unit_price(0.5, to_local(utc("2026-07-06T19:00")), A) == pytest.approx(1.125)


def test_contract_cost_for_a_full_month():
    # October 2025 has 745 hours. 1 kWh per hour at spot 0.50, October is winter.
    # Tariff per normal day: 6*0.10 + 11*0.30 + 4*0.90 + 3*0.30 = 8.40, times 31 = 260.40,
    # plus the extra night hour 0.10 = 260.50.
    # A: (745 * (0.50 + 0.10 + 0.10) + 260.50) * 1.25 = 977.50
    # B: (745 * (0.50 + 0.00 + 0.10) + 260.50) * 1.25 + one fee of 40 * 1.25 = 884.375 + 50 = 934.375
    month = hours_between(local_midnight(date(2025, 10, 1)), local_midnight(date(2025, 11, 1)))
    hours, _ = match(dict.fromkeys(month, 1.0), dict.fromkeys(month, 0.5))
    assert contract_cost(hours, CFG, A, month) == pytest.approx(977.50)
    assert contract_cost(hours, CFG, B, month) == pytest.approx(934.375)


def test_monthly_fee_is_proportional_to_the_period():
    # 15 of 30 days in November and no consumption: half a fee, 40 * 1.25 / 2 = 25
    half = hours_between(local_midnight(date(2025, 11, 1)), local_midnight(date(2025, 11, 16)))
    hours, _ = match(dict.fromkeys(half, 0.0), dict.fromkeys(half, 0.5))
    assert contract_cost(hours, CFG, B, half) == pytest.approx(25.0)


def test_missing_prices_do_not_make_the_monthly_fee_smaller():
    # All 30 days of November have readings of 0 kWh, but the last 10 have no price. The fee is still 40 * 1.25 = 50.
    month = hours_between(local_midnight(date(2025, 11, 1)), local_midnight(date(2025, 12, 1)))
    hours, unpriced = match(dict.fromkeys(month, 0.0), dict.fromkeys(month[:480], 0.5))
    assert (len(hours), len(unpriced)) == (480, 240)
    assert contract_cost(hours, CFG, B, month) == pytest.approx(50.0)


def test_band_and_season_table():
    data = {utc("2026-01-05T17:00"): (1.0, 0.2), utc("2026-01-05T18:00"): (3.0, 0.6), utc("2026-07-06T00:00"): (0.0, 0.1)}
    hours, _ = match({h: v[0] for h, v in data.items()}, {h: v[1] for h, v in data.items()})
    winter, summer = by_band_and_season(hours, CFG, A)
    # Winter peak: (0.2+1.1)*1.25 = 1.625 and (0.6+1.1)*1.25 = 2.125. Weighted: (1.625 + 3*2.125) / 4 = 2.00
    assert (winter.season, winter.band, winter.kwh) == ("winter", "peak", 4.0)
    assert (winter.mean_price, winter.paid_price) == (pytest.approx(1.875), pytest.approx(2.0))
    # Summer night: (0.1+0.3)*1.25 = 0.50, and nothing was used.
    assert (summer.season, summer.band, summer.mean_price) == ("summer", "night", pytest.approx(0.5))
    assert summer.paid_price is None


def flat_spot(first: date, last: date, changes: dict | None = None) -> dict:
    return dict.fromkeys(hours_between(local_midnight(first), local_midnight(last)), 0.5) | (changes or {})


def span(spot: dict) -> list:
    """The period when the consumption file covers the same days as the prices."""
    return hours_between(min(spot), max(spot) + HOUR)


def test_shifting_a_load_to_the_cheapest_night_hours():
    # 5 kWh at 2 kW = 2 + 2 + 1 kWh. Contract A, winter, spot 0.50 except where noted.
    # Local 03:00 = 02:00 UTC costs 0.10 and 04:00 = 03:00 UTC costs 0.20.
    # On arrival, 17-20:       5 * (0.5+0.1+0.9+0.1)*1.25 = 5 * 2.00 = 10.00
    # Timer, 22, 23 and 00:    4 * (0.5+0.1+0.3+0.1)*1.25 + 1 * (0.5+0.1+0.1+0.1)*1.25 = 5.00 + 1.00 = 6.00
    # Cheapest, 03, 04, other: 2 * 0.4*1.25 + 2 * 0.5*1.25 + 1 * 0.8*1.25 = 1.00 + 1.25 + 1.00 = 3.25
    spot = flat_spot(date(2026, 1, 5), date(2026, 1, 7), {utc("2026-01-06T02:00"): 0.1, utc("2026-01-06T03:00"): 0.2})
    result = shift_load(spot, CFG, A, span(spot))
    assert (result.days, result.skipped_days) == (1, 0)
    assert result.unmanaged == pytest.approx(10.0)
    assert result.timer == pytest.approx(6.0)
    assert result.cheapest == pytest.approx(3.25)


def test_grid_tariff_counts_when_hours_are_ranked():
    # Spot is lowest at 22:00 local (21:00 UTC), but the evening tariff makes 22:00 dearer than the night hours:
    # 22:00: (0.35+0.1+0.3+0.1)*1.25 = 1.0625. Night: (0.5+0.1+0.1+0.1)*1.25 = 1.00, times 5 kWh = 5.00
    spot = flat_spot(date(2026, 1, 5), date(2026, 1, 7), {utc("2026-01-05T21:00"): 0.35})
    assert shift_load(spot, CFG, A, span(spot)).cheapest == pytest.approx(5.0)


def test_day_with_a_missing_price_is_skipped_and_counted():
    spot = flat_spot(date(2026, 1, 5), date(2026, 1, 8))
    del spot[utc("2026-01-06T02:00")]  # in the first night
    result = shift_load(spot, CFG, A, span(spot))
    assert (result.days, result.skipped_days, result.unmanaged) == (1, 1, pytest.approx(10.0))


def test_nights_without_prices_at_the_edge_of_the_period_are_counted_as_skipped():
    # Readings for 5-7 January, prices only for 5 and 6. The night 5-6 is complete and 6-7 lacks prices.
    # The night 7-8 is outside the period, so it is neither priced nor counted.
    period = hours_between(local_midnight(date(2026, 1, 5)), local_midnight(date(2026, 1, 8)))
    result = shift_load(flat_spot(date(2026, 1, 5), date(2026, 1, 7)), CFG, A, period)
    assert (result.days, result.skipped_days) == (1, 1)


def test_nothing_is_charged_before_the_car_is_home():
    # Home at 23:00, window 22-06, 2 kWh at 2 kW. 22:00 (21:00 UTC) is almost free, but the car is not there yet.
    # Timer at 23:00: 2 * (0.5+0.1+0.3+0.1)*1.25 = 2.50. Cheapest is a night hour: 2 * (0.5+0.1+0.1+0.1)*1.25 = 2.00
    spot = flat_spot(date(2026, 1, 5), date(2026, 1, 7), {utc("2026-01-05T21:00"): 0.01})
    result = shift_load(spot, make_config(flexible_load=FlexibleLoad(2, 2, 23, (22, 6))), A, span(spot))
    assert (result.days, result.timer, result.cheapest) == (1, pytest.approx(2.5), pytest.approx(2.0))


@pytest.mark.parametrize("home, window, first, last", [
    (17, (18, 23), "05 18", "05 22"),  # an evening window is the same evening, not the next one
    (20, (18, 23), "05 20", "05 22"),
    (17, (0, 6), "06 00", "06 05"),
    (17, (22, 6), "05 22", "06 05"),
    (17, (9, 15), "06 09", "06 14"),  # over for today
    (17, (18, 0), "05 18", "05 23"),
    (1, (22, 6), "05 01", "05 05"),  # home after midnight: the night that is already running, not the next one
    (6, (22, 6), "05 22", "06 05"),
])
def test_which_day_the_window_is_on(home, window, first, last):
    _, night = _charging_hours(date(2026, 1, 5), FlexibleLoad(1, 1, home, window))
    assert [f"{to_local(h):%d %H}" for h in (night[0], night[-1])] == [first, last]


def test_a_window_that_closes_at_the_hour_that_does_not_exist():
    # 29 March 2026: home at 02:00 is 03:00, when the window [22, 3] has just closed. So it is the next night.
    _, night = _charging_hours(date(2026, 3, 29), FlexibleLoad(1, 1, 2, (22, 3)))
    assert [f"{to_local(h):%d %H}" for h in (night[0], night[-1])] == ["29 22", "30 02"]


def test_a_night_that_is_too_short_does_not_stop_the_others():
    # 8 kWh at 1 kW fits in 22-06, except on the night of 28-29 March 2026, which is an hour shorter.
    spot = flat_spot(date(2026, 3, 27), date(2026, 3, 31))
    result = shift_load(spot, make_config(flexible_load=FlexibleLoad(8, 1, 8, (22, 6))), A, span(spot))
    assert (result.days, result.skipped_days, result.short_days) == (2, 0, 1)


def test_night_window_that_ends_at_midnight_needs_no_prices_from_the_next_day():
    # One day of prices. 4 kWh at 2 kW, winter, spot 0.50.
    # On arrival, 17 and 18: 4 * (0.5+0.1+0.9+0.1)*1.25 = 8.00. Night, 22 and 23: 4 * (0.5+0.1+0.3+0.1)*1.25 = 5.00
    spot = flat_spot(date(2026, 1, 5), date(2026, 1, 6))
    result = shift_load(spot, make_config(flexible_load=FlexibleLoad(4, 2, 17, (22, 0))), A, span(spot))
    assert (result.days, result.skipped_days) == (1, 0)
    assert (result.unmanaged, result.timer, result.cheapest) == (pytest.approx(8), pytest.approx(5), pytest.approx(5))


@pytest.mark.parametrize("day, hours_in_window", [(date(2026, 3, 28), 7), (date(2025, 10, 25), 9), (date(2026, 1, 5), 8)])
def test_night_window_follows_the_clock_change(day, hours_in_window):
    # 1 kW for as many hours as the window has: it fits exactly, and one hour more does not.
    spot = flat_spot(day, date.fromordinal(day.toordinal() + 2))
    fits = make_config(flexible_load=FlexibleLoad(hours_in_window, 1, 8, (22, 6)))
    assert shift_load(spot, fits, A, span(spot)).days == 1
    result = shift_load(spot, make_config(flexible_load=FlexibleLoad(hours_in_window + 1, 1, 8, (22, 6))), A, span(spot))
    assert (result.days, result.short_days) == (0, 1)


def test_price_after_the_last_charging_hour_is_not_needed():
    # 2.1 kWh at 0.3 kW is exactly 7 hours: 10 to 16 local. The price for 17:00 (16:00 UTC) is missing.
    # In floating point 2.1 / 0.3 is a little more than 7, which would ask for an eighth hour.
    # On arrival: 2.1 * (0.5+0.1+0.3+0.1)*1.25 = 2.1 * 1.25 = 2.625
    assert 2.1 / 0.3 > 7
    spot = flat_spot(date(2026, 1, 5), date(2026, 1, 7))
    del spot[utc("2026-01-05T16:00")]
    result = shift_load(spot, make_config(flexible_load=FlexibleLoad(2.1, 0.3, 10, (22, 6))), A, span(spot))
    assert (result.days, result.unmanaged) == (1, pytest.approx(2.625))


@pytest.mark.parametrize("day, used, not_used", [
    # 29 March 2026: 02:00 does not exist, so charging starts at 03:00 = 01:00 UTC.
    (date(2026, 3, 29), "2026-03-29T01:00", "2026-03-29T00:00"),
    # 26 October 2025: 02:00 happens twice. The first one is 00:00 UTC, the second 01:00 UTC.
    (date(2025, 10, 26), "2025-10-26T00:00", "2025-10-26T01:00"),
])
def test_start_time_on_the_night_of_a_clock_change(day, used, not_used):
    # Winter night (March and October): spot 1.70 in the hour used, (1.7+0.1+0.1+0.1)*1.25 = 2.50 for 1 kWh.
    # The neighbouring hour costs 9.70 and would give 12.50.
    spot = flat_spot(day, date.fromordinal(day.toordinal() + 1), {utc(used): 1.7, utc(not_used): 9.7})
    result = shift_load(spot, make_config(flexible_load=FlexibleLoad(1, 1, 2, (22, 6))), A, span(spot))
    assert (result.days, result.unmanaged) == (1, pytest.approx(2.5))


def test_tariff_bands_must_cover_the_day_once_and_have_unique_names():
    with pytest.raises(DataError, match="24 hours"):
        make_config(bands=(Band("night", 0, 6, 0.1, 0.1), Band("day", 7, 24, 0.1, 0.1)))
    with pytest.raises(DataError, match="same name"):
        make_config(bands=(Band("night", 0, 6, 0.1, 0.1), Band("night", 6, 24, 0.1, 0.1)))


def test_chart_leaves_clock_hours_without_data_blank(tmp_path, monkeypatch):
    from matplotlib import pyplot as plt
    figures = []
    monkeypatch.setattr(plt, "close", figures.append)
    # Local 11:00 and 13:00 in January. 11:00: (0.5+0.1+0.3+0.1)*1.25 = 1.25
    times = utc("2026-01-05T10:00"), utc("2026-01-05T12:00")
    hours, _ = match(dict.fromkeys(times, 2.0), dict.fromkeys(times, 0.5))
    save_chart(hours, CFG, A, tmp_path / "chart.png")
    prices, usage = figures[0].axes
    assert [line.get_label() for line in prices.lines] == ["winter"]
    drawn = {x: y for x, y in enumerate(prices.lines[0].get_ydata()) if y == y}  # nan != nan
    assert drawn == {11: pytest.approx(1.25), 13: pytest.approx(1.25)}
    assert [i for i, bar in enumerate(usage.patches) if bar.get_height() == bar.get_height()] == [11, 13]

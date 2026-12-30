import io
import json
import urllib.error
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from helpers import record, utc

from spotcost import DataError, prices
from spotcost.prices import fetch_records, hourly_means, load_records
from spotcost.timeaxis import hours_between, local_midnight


def test_quarter_hours_are_averaged_to_an_hourly_price_per_kwh():
    # (100 + 200 + 300 + 1000) / 4 = 400 DKK/MWh = 0.4 DKK/kWh. The first quarter alone would give 0.1.
    records = [record("2026-01-05T10:00:00", 100), record("2026-01-05T10:15:00", 200),
               record("2026-01-05T10:30:00", 300), record("2026-01-05T10:45:00", 1000),
               *(record(f"2026-01-05T11:{m}:00", -80) for m in ("00", "15", "30", "45"))]
    assert hourly_means(records, "DK1") == {
        utc("2026-01-05T10:00"): pytest.approx(0.4),
        utc("2026-01-05T11:00"): pytest.approx(-0.08),  # negative prices are real and are kept
    }


def test_the_two_october_hours_are_not_averaged_together():
    first = [record(f"2025-10-26T00:{m}:00", 100) for m in ("00", "15", "30", "45")]
    second = [record(f"2025-10-26T01:{m}:00", 300) for m in ("00", "15", "30", "45")]
    assert hourly_means(first + second, "DK1") == {
        utc("2025-10-26T00:00"): pytest.approx(0.1), utc("2025-10-26T01:00"): pytest.approx(0.3)}


@pytest.mark.parametrize("last_quarter", [[], [record("2026-01-05T10:45:00", None)]])
def test_hour_with_a_missing_quarter_gets_no_price(last_quarter):
    records = [record(f"2026-01-05T10:{m}:00", 100) for m in ("00", "15", "30")] + last_quarter
    assert hourly_means(records, "DK1") == {}


def test_other_price_area_is_ignored_and_conflicting_prices_are_rejected():
    quarters = [record(f"2026-01-05T10:{m}:00", 100) for m in ("00", "15", "30", "45")]
    other = [record("2026-01-05T10:00:00", 999, area="DK2")]
    assert hourly_means(quarters + other + quarters, "DK1") == {utc("2026-01-05T10:00"): pytest.approx(0.1)}
    with pytest.raises(DataError, match="Two different"):
        hourly_means(quarters + [record("2026-01-05T10:00:00", 999)], "DK1")


@pytest.mark.parametrize("body", ["[]", "<html>", '{"records": null}'])
def test_file_that_is_not_an_api_response(tmp_path, body):
    path = tmp_path / "x.json"
    path.write_text(body)
    with pytest.raises(DataError, match="not a JSON response"):
        load_records(path)


@pytest.mark.parametrize("bad", [None, {"PriceArea": "DK1"}, record("yesterday", 100), record("2026-01-05T10:00:00", "100"),
                                 record("2026-01-05T10:00:00", True), record("2026-01-05T10:00:00", float("inf"))])
def test_broken_price_record_is_shown_in_the_error(bad):
    with pytest.raises(DataError, match="Not a DayAheadPrices record"):
        hourly_means([bad], "DK1")


@pytest.mark.parametrize("time", ["10:00:00+02:00", "10:00:00Z", "10:00:30", "10:05:00"])
def test_price_time_must_be_an_exact_quarter_hour_without_offset(time):
    # 10:00+02:00 is 08:00 UTC. Read as 10:00 UTC, it would complete the wrong hour together with the other three.
    others = [record(f"2026-01-05T10:{m}:00", 100) for m in ("15", "30", "45")]
    with pytest.raises(DataError, match="Not a DayAheadPrices record.*10:0"):
        hourly_means([record(f"2026-01-05T{time}", 100), *others], "DK1")


@pytest.fixture
def fake_api(monkeypatch):
    """Answers like the API with an invented flat price, up to and including 10 December 2025."""
    calls = []

    def urlopen(request, timeout):
        query = {k: v[0] for k, v in parse_qs(urlparse(request.full_url).query).items()}
        calls.append((query["start"], query["end"]))
        assert json.loads(query["filter"]) == {"PriceArea": ["DK1"]} and query["limit"] == "0"
        end = min(local_midnight(date.fromisoformat(query["end"])), local_midnight(date(2025, 12, 11)))
        records = [record(f"{h + timedelta(minutes=m):%Y-%m-%dT%H:%M:%S}", 500)
                   for h in hours_between(local_midnight(date.fromisoformat(query["start"])), end)
                   for m in (0, 15, 30, 45)]
        return io.BytesIO(json.dumps({"records": records}).encode())

    monkeypatch.setattr(prices.urllib.request, "urlopen", urlopen)
    return calls


def test_complete_months_are_cached_and_the_current_month_is_fetched_again(fake_api, tmp_path):
    period = date(2025, 9, 20), date(2025, 12, 5)  # the dataset starts in October
    first = fetch_records(*period, "DK1", tmp_path)
    assert fake_api == [("2025-10-01", "2026-01-01")]  # one request, because of the rate limit
    # October has 31 days and one extra hour: 745 hours. November 720. Ten days of December 240.
    assert len(first) == (745 + 720 + 240) * 4
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "DayAheadPrices_DK1_2025-10.json", "DayAheadPrices_DK1_2025-11.json"]
    fake_api.clear()
    assert fetch_records(*period, "DK1", tmp_path) == first
    assert fake_api == [("2025-12-01", "2026-01-01")]
    fake_api.clear()
    assert len(fetch_records(date(2025, 10, 1), date(2025, 11, 30), "DK1", tmp_path)) == (745 + 720) * 4
    assert fake_api == []


def test_a_cached_month_in_the_middle_is_not_added_twice(fake_api, tmp_path):
    fetch_records(date(2025, 11, 1), date(2025, 11, 30), "DK1", tmp_path)
    records = fetch_records(date(2025, 10, 1), date(2025, 12, 5), "DK1", tmp_path)
    assert len(records) == (745 + 720 + 240) * 4


def test_rate_limit_and_network_errors_have_a_readable_message(monkeypatch, tmp_path):
    def fail_with(error):
        def urlopen(request, timeout):
            raise error
        monkeypatch.setattr(prices.urllib.request, "urlopen", urlopen)

    fail_with(urllib.error.HTTPError("https://example.com", 429, "Too Many Requests", {"Retry-After": "55"}, None))
    with pytest.raises(DataError, match="429.*Retry-After: 55"):
        fetch_records(date(2025, 10, 1), date(2025, 10, 2), "DK1", tmp_path)
    fail_with(urllib.error.HTTPError("https://example.com", 429, "Too Many Requests", {}, None))
    with pytest.raises(DataError, match="429.*Retry-After: not given"):
        fetch_records(date(2025, 10, 1), date(2025, 10, 2), "DK1", tmp_path)
    fail_with(urllib.error.URLError("no route"))
    with pytest.raises(DataError, match="could not be reached: no route"):
        fetch_records(date(2025, 10, 1), date(2025, 10, 2), "DK1", tmp_path)
    assert list(tmp_path.iterdir()) == []

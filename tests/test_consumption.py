from pathlib import Path

import pytest
from helpers import utc

from spotcost import DataError
from spotcost.consumption import load_consumption, missing_hours

FIXTURE = Path(__file__).parent / "fixtures" / "export_autumn.csv"
HEADER = "Fradato;Tildato;Forbrug i kWh\n"


def write(tmp_path, *rows, header=HEADER):
    path = tmp_path / "export.csv"
    path.write_text(header + "".join(";".join([f'="{a}"', f'="{b}"', *rest]) + "\n" for a, b, *rest in rows), "utf-8")
    return path


def test_export_format_with_bom_excel_quoting_and_decimal_comma():
    assert FIXTURE.read_bytes().startswith(b"\xef\xbb\xbf")
    assert list(load_consumption(FIXTURE).values()) == [0.1, 0.2, 0.3, 1.5]


def test_repeated_hour_in_october_becomes_two_different_utc_hours():
    # Clocks go back at 03:00 CEST = 01:00 UTC. The first 02:00 is UTC+2, the second UTC+1.
    data = load_consumption(FIXTURE)
    assert data[utc("2025-10-26T00:00")] == 0.2
    assert data[utc("2025-10-26T01:00")] == 0.3
    assert missing_hours(data) == []


def test_repeated_hour_does_not_depend_on_row_order(tmp_path):
    lines = FIXTURE.read_text("utf-8-sig").splitlines()
    path = tmp_path / "newest_first.csv"
    path.write_text("\n".join([lines[0], *reversed(lines[1:])]), "utf-8")
    assert load_consumption(path) == load_consumption(FIXTURE)


def test_losing_one_of_the_two_october_hours_is_reported(tmp_path):
    path = write(tmp_path, ("26-10-2025 01:00", "26-10-2025 02:00", "1"),
                 ("26-10-2025 02:00", "26-10-2025 03:00", "1"))
    assert missing_hours(load_consumption(path)) == [utc("2025-10-26T00:00")]


def test_skipped_hour_in_march_is_not_a_gap(tmp_path):
    path = write(tmp_path, ("29-03-2026 01:00", "29-03-2026 03:00", "1"),
                 ("29-03-2026 03:00", "29-03-2026 04:00", "2"))
    data = load_consumption(path)
    assert data == {utc("2026-03-29T00:00"): 1.0, utc("2026-03-29T01:00"): 2.0}
    assert missing_hours(data) == []


def test_missing_row_and_empty_value_are_gaps_not_zeros(tmp_path):
    path = write(tmp_path, ("10-06-2026 10:00", "10-06-2026 11:00", "1"),
                 ("10-06-2026 11:00", "10-06-2026 12:00", ""),
                 ("10-06-2026 13:00", "10-06-2026 14:00", "0"))
    data = load_consumption(path)
    assert missing_hours(data) == [utc("2026-06-10T09:00"), utc("2026-06-10T10:00")]
    assert data[utc("2026-06-10T11:00")] == 0.0


def test_empty_values_in_the_first_and_last_row_are_gaps_too(tmp_path):
    path = write(tmp_path, ("10-06-2026 10:00", "10-06-2026 11:00", ""),
                 ("10-06-2026 11:00", "10-06-2026 12:00", "1"),
                 ("10-06-2026 12:00", "10-06-2026 13:00", ""))
    assert missing_hours(load_consumption(path)) == [utc("2026-06-10T08:00"), utc("2026-06-10T10:00")]


@pytest.mark.parametrize("row, message", [
    (("29-03-2026 02:00", "29-03-2026 03:00", "1"), "not one whole clock hour"),  # does not exist
    (("10-06-2026 10:00", "10-06-2026 10:15", "1"), "not one whole clock hour"),  # quarter-hour export
    (("10-06-2026 10:15", "10-06-2026 11:15", "1"), "line 2.*not one whole clock hour"),  # would never match a price
    (("10-06-2026 10:00", "10-06-2026 11:00", "1.5"), "decimal comma"),
    (("2026-06-10 10:00", "2026-06-10 11:00", "1"), "line 2"),
    (("10-06-2026 10:00", "10-06-2026 11:00", "1", "5"), "line 2.*3 fields"),  # is it 1, 5 or 1.5 kWh?
    (("10-06-2026 10:00", "10-06-2026 11:00", "1", ""), "line 2.*3 fields"),
    (("10-06-2026 10:00", "10-06-2026 11:00"), "line 2.*3 fields"),  # cut off, not a missing reading
])
def test_input_that_would_need_a_guess_is_rejected(tmp_path, row, message):
    with pytest.raises(DataError, match=message):
        load_consumption(write(tmp_path, row))


def test_duplicate_hour_is_rejected(tmp_path):
    row = ("10-06-2026 10:00", "10-06-2026 11:00", "1")
    with pytest.raises(DataError, match="line 3.*more than once"):
        load_consumption(write(tmp_path, row, row))


def test_a_column_that_appears_twice_is_rejected(tmp_path):
    with pytest.raises(DataError, match="line 1.*more than once: Forbrug i kWh"):
        load_consumption(write(tmp_path, ("10-06-2026 10:00", "10-06-2026 11:00", "1,0"),
                               header="Fradato;Tildato;Forbrug i kWh;Forbrug i kWh\n"))


def test_wrong_columns_are_named(tmp_path):
    with pytest.raises(DataError, match="Tildato"):
        load_consumption(write(tmp_path, header="Fradato;Forbrug i kWh\n"))


def test_a_file_in_another_encoding_gives_a_short_error(tmp_path):
    path = tmp_path / "excel.csv"
    path.write_bytes('Målepunkt;Fradato;Tildato;Forbrug i kWh\n1;01-01-2026 00:00;01-01-2026 01:00;1,0\n'.encode("cp1252"))
    with pytest.raises(DataError, match="UTF-8"):
        load_consumption(path)

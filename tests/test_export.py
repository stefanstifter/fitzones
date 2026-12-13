import csv
import io
import json
from datetime import datetime, timezone

import pytest

import fitbuilder as fb
from fitzones.cli import main
from fitzones.export import COLUMNS, LEGACY_COLUMNS, hms
from fitzones.sync import sync

OLD_HEADER = ["Date", "Distance in km", "Duration (total)", "Time in Z1",
              "Time in Z2", "Time in Z3", "Time in Z4", "Time in Z5",
              "Duration (moving)"]


def ride(year, month, day, records=None, **kwargs):
    start = datetime(year, month, day, 8, 0, 0, tzinfo=timezone.utc)
    return fb.build_activity(records(start) if records else
                             fb.default_records(600, start=start),
                             start=start, **kwargs)


def zoned_records(start):
    """600 s: heart rate 100 for 5 min then 130; power 100 W then 200 W."""
    return fb.records(
        range(601), start=start,
        heart_rate=lambda i: 100 if i <= 300 else 130,
        power=lambda i: 100 if i <= 300 else 200,
        enhanced_speed=6.0, distance=lambda i: 6.0 * i)


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FITZONES_SOURCE", raising=False)
    monkeypatch.delenv("FITZONES_OUT", raising=False)
    source = tmp_path / "fit"
    source.mkdir()
    (source / "b-march.fit").write_bytes(ride(
        2026, 3, 15, zoned_records,
        session={"total_distance": 3600.0, "total_elapsed_time": 700.0,
                 "total_timer_time": 600.0}))
    (source / "a-june.fit").write_bytes(ride(2026, 6, 10, zoned_records))
    start = datetime(2026, 1, 5, 8, tzinfo=timezone.utc)
    (source / "c-january-run.fit").write_bytes(fb.build_activity(
        fb.records(range(121), start=start, heart_rate=150,
                   enhanced_speed=3.0),
        start=start, sport="running", sub_sport="generic",
        time_in_zone=None, zones_target=None))
    data = tmp_path / "data"
    sync(source, data)
    return data


def export(capsys, *argv):
    code = main(["export", "csv", "-o", "-", *argv])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    return list(csv.DictReader(io.StringIO(captured.out))), captured.out


def test_hms():
    assert hms(0) == "00:00:00"
    assert hms(3725.4) == "01:02:05"
    assert hms(None) == ""


def test_old_columns_come_first_with_their_old_names():
    assert LEGACY_COLUMNS == OLD_HEADER
    assert COLUMNS[:9] == OLD_HEADER


def test_rows_are_sorted_by_start_time(out, capsys):
    rows, text = export(capsys)
    assert text.splitlines()[0].split(",") == COLUMNS
    assert [r["id"] for r in rows] == ["c-january-run", "b-march", "a-june"]


def test_old_columns_have_the_old_formats(out, capsys):
    rows, _ = export(capsys)
    row = rows[1]
    assert row["Date"] == "2026-03-15"
    assert row["Distance in km"] == "3.60"
    assert row["Duration (total)"] == "00:11:40"
    assert row["Duration (moving)"] == "00:10:00"
    # Device bounds 80/100/120/140/160: 100 bpm is Z2, 130 bpm is Z3.
    assert row["Time in Z1"] == "00:00:00"
    assert row["Time in Z2"] == "00:05:00"
    assert row["Time in Z3"] == "00:05:00"
    assert row["Time in Z4"] == "00:00:00"
    assert row["Time in Z5"] == "00:00:00"


def test_new_columns_with_device_zones(out, capsys):
    rows, _ = export(capsys)
    row = rows[1]
    assert row["sport"] == "cycling"
    assert row["sub_sport"] == "gravel_cycling"
    assert row["start_time_local"] == "2026-03-15T09:00:00+01:00"
    assert row["timer_time_s"] == "600"
    assert row["distance_km"] == "3.60"
    assert row["avg_hr"] == "115" and row["max_hr"] == "130"
    assert row["avg_power_w"] == "150"
    assert row["hr_below_z1_s"] == "0"
    assert [row[f"hr_z{z}_s"] for z in range(1, 6)] == [
        "0", "300", "300", "0", "0"]
    # Device bounds 110/150/180/210/...: 100 W is Z1, 200 W is Z4.
    assert [row[f"power_z{z}_s"] for z in range(1, 8)] == [
        "300", "0", "0", "300", "0", "0", "0"]
    assert row["best_power_5s_w"] == "200"
    assert row["best_power_5min_w"] == "200"
    assert row["best_power_20min_w"] == ""
    assert row["hr_zone_bounds"] == "80 100 120 140 160"
    assert row["power_zone_bounds"] == "110 150 180 210 240 300"
    assert row["zones_source"] == "device"
    assert row["flags"] == ""


def test_zone_cells_are_empty_without_bounds(out, capsys):
    rows, _ = export(capsys)
    run = rows[0]
    assert run["id"] == "c-january-run"
    assert run["Time in Z1"] == "" and run["Time in Z5"] == ""
    assert run["hr_z3_s"] == "" and run["hr_below_z1_s"] == ""
    assert run["power_z1_s"] == ""
    assert run["avg_power_w"] == "" and run["avg_hr"] == "150"
    assert run["hr_zone_bounds"] == ""
    assert "device_settings_missing" in run["flags"]


def test_zones_file_replaces_the_device_zones(out, capsys, tmp_path):
    zones = {
        "zones_version": 1,
        "hr": [
            {"valid_from": "2026-03-01", "sport": None,
             "bounds": [90, 101, 120, 131, 150]},
            {"valid_from": "2026-01-01", "sport": "running",
             "bounds": [100, 120, 140, 150, 170]},
        ],
        "power": [{"valid_from": "2026-06-01", "ftp_w": 200,
                   "percent_ftp": [55, 75, 90, 105, 120, 150]}],
    }
    path = tmp_path / "zones.json"
    path.write_text(json.dumps(zones))
    rows, _ = export(capsys, "--zones", str(path))
    run, march, june = rows
    assert {r["zones_source"] for r in rows} == {"file"}
    # 100 bpm is below the Z2 bound 101; 130 bpm is below the Z4 bound 131.
    assert [march[f"hr_z{z}_s"] for z in range(1, 6)] == [
        "300", "0", "300", "0", "0"]
    assert march["hr_zone_bounds"] == "90 101 120 131 150"
    # Power zones start in June: the March ride has none.
    assert march["power_z1_s"] == "" and march["power_zone_bounds"] == ""
    assert june["power_zone_bounds"] == "110 150 180 210 240 300"
    assert [june[f"power_z{z}_s"] for z in range(1, 8)] == [
        "300", "0", "0", "300", "0", "0", "0"]
    # The run uses the running entry: 150 bpm is Z4 there.
    assert run["hr_z4_s"] == "120" and run["Time in Z4"] == "00:02:00"


def test_invalid_zones_file_exits_2(out, capsys, tmp_path):
    path = tmp_path / "zones.json"
    path.write_text(json.dumps({"zones_version": 1, "hr": [
        {"valid_from": "2026-01-01", "bounds": [1, 2]}]}))
    assert main(["export", "csv", "-o", "-", "--zones", str(path)]) == 2
    assert "hr entry 1" in capsys.readouterr().err


def test_filters(out, capsys):
    rows, _ = export(capsys, "--sport", "cycling")
    assert [r["id"] for r in rows] == ["b-march", "a-june"]
    rows, _ = export(capsys, "--since", "2026-03-15", "--until", "2026-03-15")
    assert [r["id"] for r in rows] == ["b-march"]
    rows, _ = export(capsys, "--sport", "swimming")
    assert rows == []


def test_default_file_is_rewritten_not_appended(out, capsys):
    assert main(["export", "csv"]) == 0
    captured = capsys.readouterr()
    target = out / "export" / "activities.csv"
    assert captured.out == ""
    assert f"wrote 3 rows to {target}" in captured.err
    first = target.read_text()
    assert main(["export", "csv", "--quiet"]) == 0
    assert target.read_text() == first
    assert len(first.splitlines()) == 4


def test_output_to_a_given_file(out, capsys, tmp_path):
    target = tmp_path / "elsewhere" / "my.csv"
    assert main(["export", "csv", "-o", str(target), "--quiet"]) == 0
    assert len(target.read_text().splitlines()) == 4


def test_json_reports_the_file_and_the_number_of_rows(out, capsys, tmp_path):
    assert main(["export", "csv", "--json"]) == 0
    captured = capsys.readouterr()
    target = out / "export" / "activities.csv"
    assert json.loads(captured.out) == {
        "path": str(target), "rows": 3, "failed": []}
    assert captured.err == ""
    assert len(target.read_text().splitlines()) == 4

    target = tmp_path / "rides.csv"
    assert main(["export", "csv", "--json", "--sport", "cycling",
                 "-o", str(target)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "path": str(target), "rows": 2, "failed": []}


def test_json_names_activities_that_cannot_be_read(out, capsys):
    (out / "activities/2026/b-march.json").write_text("{ nope")
    assert main(["export", "csv", "--json"]) == 1
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["rows"] == 2 and report["failed"] == ["b-march"]
    assert "cannot read activities/2026/b-march.json" in captured.err


def test_json_with_csv_on_standard_output_exits_2(out, capsys):
    assert main(["export", "csv", "--json", "-o", "-"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "standard output" in captured.err


def test_unknown_format_exits_2(out, capsys):
    assert main(["export", "xlsx"]) == 2

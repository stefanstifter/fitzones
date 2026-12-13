import json
from datetime import date

import pytest

from fitzones.config import UsageError
from fitzones.zones import (
    device_hr_bounds,
    device_power_bounds,
    load_zones_file,
    parse_zones,
    round_half_up,
    time_in_zones,
)

HR = [80, 100, 120, 140, 160]


def hr_hist(values: dict) -> dict:
    low, high = min(values), max(values)
    return {"first_bpm": low,
            "seconds": [values.get(v, 0) for v in range(low, high + 1)]}


def test_a_boundary_value_falls_into_the_upper_zone():
    times = time_in_zones(hr_hist({119: 10, 120: 20}), HR)
    assert times == [0, 0, 10, 20, 0, 0]


def test_below_the_first_and_above_the_last_bound():
    times = time_in_zones(hr_hist({60: 5, 79: 1, 80: 2, 160: 3, 200: 4}), HR)
    assert times == [6, 2, 0, 0, 0, 7]


def test_every_second_lands_in_exactly_one_slot():
    histogram = hr_hist({v: 1 for v in range(50, 200)})
    times = time_in_zones(histogram, HR)
    assert sum(times) == 150
    assert times == [30, 20, 20, 20, 20, 40]


def test_power_histogram_and_seven_zones():
    histogram = {"first_w": 0, "bin_w": 1,
                 "seconds": [7] + [0] * 109 + [3] + [0] * 189 + [2]}
    times = time_in_zones(histogram, [110, 150, 180, 210, 240, 300])
    assert times == [7, 3, 0, 0, 0, 0, 2]


def test_fractional_seconds_are_kept():
    assert time_in_zones({"first_bpm": 100, "seconds": [1.5, 0.25]}, HR) == [
        0, 0, 1.75, 0, 0, 0]


def test_no_histogram_gives_none():
    assert time_in_zones(None, HR) is None


def test_device_heart_rate_bounds():
    assert device_hr_bounds(
        {"hr_zone_bounds": [80, 100, 120, 140, 160, 180]}) == [
        80, 100, 120, 140, 160]
    assert device_hr_bounds({"hr_zone_bounds": None}) is None
    assert device_hr_bounds({"hr_zone_bounds": [80, 100, 120]}) is None
    assert device_hr_bounds({}) is None


@pytest.mark.parametrize("raw, expected", [
    ([0, 110, 150, 180, 210, 240, 300, 300], [110, 150, 180, 210, 240, 300]),
    ([0, 165, 225, 270, 315, 360, 450, 4000], [165, 225, 270, 315, 360, 450]),
    ([0, 55, 75, 90, 105, 120, 150, 100], [55, 75, 90, 105, 120, 150]),
    ([0, 110, 150], None),
    (None, None),
])
def test_device_power_bounds(raw, expected):
    assert device_power_bounds({"power_zone_bounds": raw}) == expected


def test_round_half_up():
    assert round_half_up(100.5) == 101
    assert round_half_up(101.5) == 102
    assert round_half_up(100.26) == 100


ZONES = {
    "zones_version": 1,
    "hr": [
        {"valid_from": "2025-01-01", "sport": None, "bounds": HR},
        {"valid_from": "2026-07-01", "sport": None,
         "bounds": [90, 110, 130, 150, 170]},
        {"valid_from": "2026-01-01", "sport": "running",
         "bounds": [100, 120, 140, 160, 180]},
    ],
    "power": [
        {"valid_from": "2025-01-01", "ftp_w": 200,
         "percent_ftp": [50, 70, 90, 110, 130, 150]},
        {"valid_from": "2026-07-01", "ftp_w": 250,
         "percent_ftp": [55, 75, 90, 105, 120, 150]},
    ],
}


def test_zones_file_date_selection():
    zones = parse_zones(ZONES)
    assert zones.hr_bounds(date(2025, 1, 1), "cycling") == HR
    assert zones.hr_bounds(date(2026, 6, 30), "cycling") == HR
    assert zones.hr_bounds(date(2026, 7, 1), "cycling") == [
        90, 110, 130, 150, 170]
    assert zones.power_entry(date(2025, 1, 1)).ftp_w == 200
    assert zones.power_entry(date(2026, 6, 30)).ftp_w == 200
    assert zones.power_entry(date(2026, 7, 1)).ftp_w == 250


def test_zones_file_sport_entry_wins_over_a_general_one():
    zones = parse_zones(ZONES)
    assert zones.hr_bounds(date(2026, 9, 1), "running") == [
        100, 120, 140, 160, 180]
    # Before the running entry starts, the general one applies.
    assert zones.hr_bounds(date(2025, 6, 1), "running") == HR
    assert zones.hr_bounds(date(2026, 9, 1), None) == [90, 110, 130, 150, 170]


def test_activity_before_the_first_entry_gets_nothing():
    zones = parse_zones(ZONES)
    assert zones.hr_bounds(date(2024, 12, 31), "cycling") is None
    assert zones.power_entry(date(2024, 12, 31)) is None


def test_power_bounds_are_rounded_half_up():
    zones = parse_zones(ZONES)
    assert zones.power_entry(date(2026, 7, 1)).bounds == [
        138, 188, 225, 263, 300, 375]
    assert zones.power_entry(date(2025, 6, 1)).bounds == [
        100, 140, 180, 220, 260, 300]


def test_empty_zones_file_is_valid():
    zones = parse_zones({"zones_version": 1})
    assert zones.hr == [] and zones.power == []


@pytest.mark.parametrize("change, message", [
    (lambda z: z.update(zones_version=2), "zones_version"),
    (lambda z: z["hr"][1].update(valid_from="01.07.2026"), "hr entry 2"),
    (lambda z: z["hr"][0].update(bounds=[80, 100, 120, 140]), "hr entry 1"),
    (lambda z: z["hr"][0].update(bounds=[80, 100, 100, 140, 160]), "hr entry 1"),
    (lambda z: z["hr"][2].update(sport=5), "hr entry 3"),
    (lambda z: z["power"][0].update(ftp_w=0), "power entry 1"),
    (lambda z: z["power"][1].update(percent_ftp=[55, 75, 90]), "power entry 2"),
    (lambda z: z["power"].append("x"), "power entry 3"),
])
def test_invalid_zones_file_names_the_entry(change, message):
    data = json.loads(json.dumps(ZONES))
    change(data)
    with pytest.raises(UsageError, match=message):
        parse_zones(data)


def test_zones_file_must_be_an_object():
    with pytest.raises(UsageError):
        parse_zones([])


def test_load_zones_file(tmp_path):
    path = tmp_path / "zones.json"
    path.write_text(json.dumps(ZONES))
    assert len(load_zones_file(path).hr) == 3
    path.write_text("{ nope")
    with pytest.raises(UsageError, match="not valid JSON"):
        load_zones_file(path)
    with pytest.raises(UsageError, match="cannot read"):
        load_zones_file(tmp_path / "missing.json")

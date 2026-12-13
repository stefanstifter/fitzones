"""CSV export: one row per activity."""

from __future__ import annotations

import csv
import io
from datetime import date

from fitzones.zones import (
    ZonesFile,
    device_hr_bounds,
    device_power_bounds,
    time_in_zones,
)

# The columns of version 1's zones.csv, with their old names and formats.
LEGACY_COLUMNS = [
    "Date", "Distance in km", "Duration (total)", "Time in Z1", "Time in Z2",
    "Time in Z3", "Time in Z4", "Time in Z5", "Duration (moving)",
]
BEST_POWER = [(5, "best_power_5s_w"), (60, "best_power_1min_w"),
              (300, "best_power_5min_w"), (1200, "best_power_20min_w"),
              (3600, "best_power_60min_w")]
COLUMNS = LEGACY_COLUMNS + [
    "id", "start_time_local", "sport", "sub_sport", "timer_time_s",
    "moving_time_s", "distance_km", "ascent_m", "avg_hr", "max_hr",
    "avg_power_w", "normalized_power_w", "work_kj", "hr_below_z1_s",
    "hr_z1_s", "hr_z2_s", "hr_z3_s", "hr_z4_s", "hr_z5_s",
    "power_z1_s", "power_z2_s", "power_z3_s", "power_z4_s", "power_z5_s",
    "power_z6_s", "power_z7_s",
    *[name for _, name in BEST_POWER],
    "hr_zone_bounds", "power_zone_bounds", "zones_source", "flags",
]


def hms(value) -> str:
    """Seconds as hh:mm:ss, as version 1 wrote them."""
    if value is None:
        return ""
    total = int(round(value))
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def _cell(value) -> str:
    return "" if value is None else str(value)


def zone_bounds_for(document: dict, zones: ZonesFile | None):
    """(heart rate bounds, power bounds) for one activity."""
    settings = document["device_settings"]
    if zones is None:
        return device_hr_bounds(settings), device_power_bounds(settings)
    activity = document["activity"]
    start = activity["start_time_local"] or activity["start_time_utc"]
    day = date.fromisoformat(start[:10])
    power = zones.power_entry(day)
    return (zones.hr_bounds(day, activity["sport"]),
            power.bounds if power else None)


def row_for(document: dict, zones: ZonesFile | None) -> dict:
    activity = document["activity"]
    summary = document["summary"]
    histograms = document["histograms"]
    hr = summary["hr"] or {}
    power = summary["power"] or {}
    start = activity["start_time_local"] or activity["start_time_utc"]
    distance = activity["distance_m"]
    distance_km = "" if distance is None else f"{distance / 1000:.2f}"

    hr_bounds, power_bounds = zone_bounds_for(document, zones)
    hr_times = time_in_zones(histograms["hr"], hr_bounds) if hr_bounds else None
    power_times = (time_in_zones(histograms["power"], power_bounds)
                   if power_bounds else None)

    row = {
        "Date": start[:10],
        "Distance in km": distance_km,
        "Duration (total)": hms(activity["elapsed_time_s"]),
        "Duration (moving)": hms(activity["timer_time_s"]),
        "id": document["id"],
        "start_time_local": _cell(activity["start_time_local"]),
        "sport": _cell(activity["sport"]),
        "sub_sport": _cell(activity["sub_sport"]),
        "timer_time_s": _cell(activity["timer_time_s"]),
        "moving_time_s": _cell(activity["moving_time_s"]),
        "distance_km": distance_km,
        "ascent_m": _cell(activity["ascent_m"]),
        "avg_hr": _cell(hr.get("avg")),
        "max_hr": _cell(hr.get("max")),
        "avg_power_w": _cell(power.get("avg_w")),
        "normalized_power_w": _cell(power.get("normalized_w")),
        "work_kj": _cell(power.get("work_kj")),
        "hr_zone_bounds": " ".join(map(str, hr_bounds or [])),
        "power_zone_bounds": " ".join(map(str, power_bounds or [])),
        "zones_source": "device" if zones is None else "file",
        "flags": " ".join(document["flags"]),
    }
    for zone in range(1, 6):
        value = hr_times[zone] if hr_times else None
        row[f"Time in Z{zone}"] = hms(value)
        row[f"hr_z{zone}_s"] = _cell(value)
    row["hr_below_z1_s"] = _cell(hr_times[0] if hr_times else None)
    for zone in range(1, 8):
        row[f"power_z{zone}_s"] = _cell(
            power_times[zone - 1] if power_times else None)
    best = document["best_efforts"]
    by_duration = dict(zip(best["durations_s"], best["power_w"] or []))
    for duration, name in BEST_POWER:
        row[name] = _cell(by_duration.get(duration))
    return row


def csv_text(documents, zones: ZonesFile | None = None) -> str:
    """The whole CSV file for the documents, in the order given."""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for document in documents:
        writer.writerow(row_for(document, zones))
    return buffer.getvalue()

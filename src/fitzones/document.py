"""ParsedActivity + Timeline + Metrics -> the JSON document (a dict)."""

from __future__ import annotations

import re
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from fitzones import COMPUTE_VERSION, GENERATOR, SCHEMA_VERSION
from fitzones.fitreader import sdk_version
from fitzones.metrics import is_indoor, seconds
from fitzones.model import Metrics, ParsedActivity, Timeline

TOP_LEVEL_ORDER = [
    "schema_version", "id", "source", "activity", "devices",
    "device_settings", "device_summary", "summary", "best_efforts",
    "histograms", "flags", "laps", "pauses", "series",
]

# Column name, Record attribute, decimals (None for whole numbers).
SERIES_COLUMNS = [
    ("hr", "hr", None),
    ("power_w", "power_w", None),
    ("cadence_rpm", "cadence_rpm", None),
    ("speed_mps", "speed_mps", 3),
    ("altitude_m", "altitude_m", 1),
    ("distance_m", "distance_m", 2),
    ("lat", "lat", 6),
    ("lon", "lon", 6),
    ("temperature_c", "temperature_c", None),
    ("respiration_rate", "respiration_rate", 2),
    ("balance_right_pct", "balance_right_pct", None),
]


def activity_id(file_name: str) -> str:
    """The file name without extension, restricted to safe characters."""
    stem = file_name.rsplit("/", 1)[-1]
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    return re.sub(r"[^A-Za-z0-9._-]", "_", stem) or "_"


def utc_text(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_text(t: datetime, offset_s: int | None) -> str | None:
    if offset_s is None:
        return None
    zone = timezone(timedelta(seconds=offset_s))
    return t.astimezone(zone).replace(microsecond=0).isoformat()


def _number(value, digits: int = 3):
    """A JSON-ready number: whole floats become ints, others are rounded."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        rounded = round(value, digits)
        return int(rounded) if rounded == int(rounded) else rounded
    return None


def _whole(value) -> int | None:
    number = _number(value)
    return None if number is None else int(round(number))


def _offset_s(t: datetime, start: datetime) -> int:
    return int(round((t - start).total_seconds()))


def _devices(activity: ParsedActivity, metrics: Metrics) -> dict:
    strap = next((s for s in activity.sensors if s.type == "heart_rate"), None)
    meter = next((s for s in activity.sensors if s.type == "bike_power"), None)

    heart_rate = None
    if metrics.summary["hr"] is not None:
        if strap is not None:
            heart_rate = {"source": "strap", "manufacturer": strap.manufacturer,
                          "product": strap.product}
        elif activity.has_wrist_hr:
            heart_rate = {"source": "wrist",
                          "manufacturer": activity.recorder.get("manufacturer"),
                          "product": activity.recorder.get("product")}
        else:
            heart_rate = {"source": "unknown", "manufacturer": None,
                          "product": None}

    power = None
    if metrics.summary["power"] is not None:
        power = {
            "manufacturer": meter.manufacturer if meter else None,
            "product": meter.product if meter else None,
            "serial_number": meter.serial_number if meter else None,
            "dual_sided": any(r.balance_right_pct is not None
                              for r in activity.records),
        }

    return {
        "recorder": {
            "manufacturer": activity.recorder.get("manufacturer"),
            "product": activity.recorder.get("product"),
            "software_version": _number(
                activity.recorder.get("software_version")),
            "serial_number": activity.recorder.get("serial_number"),
        },
        "heart_rate": heart_rate,
        "power": power,
        "sensors": [
            {**asdict(sensor),
             "software_version": _number(sensor.software_version)}
            for sensor in activity.sensors
        ],
    }


def _device_settings(settings: dict) -> dict:
    return {
        "weight_kg": _number(settings.get("weight_kg"), 1),
        "resting_hr": settings.get("resting_hr"),
        "max_hr": settings.get("max_hr"),
        "threshold_hr": settings.get("threshold_hr"),
        "ftp_w": settings.get("ftp_w"),
        "hr_zone_bounds": settings.get("hr_zone_bounds"),
        "power_zone_bounds": settings.get("power_zone_bounds"),
    }


def _device_summary(summary: dict) -> dict:
    def zone_times(values):
        if values is None:
            return None
        return [seconds(v) for v in values]

    return {
        "avg_hr": summary.get("avg_hr"),
        "max_hr": summary.get("max_hr"),
        "avg_power_w": summary.get("avg_power_w"),
        "max_power_w": summary.get("max_power_w"),
        "normalized_power_w": summary.get("normalized_power_w"),
        "intensity_factor": _number(summary.get("intensity_factor")),
        "tss": _number(summary.get("tss"), 1),
        "work_kj": _number(summary.get("work_kj"), 1),
        "avg_cadence_rpm": summary.get("avg_cadence_rpm"),
        "max_cadence_rpm": summary.get("max_cadence_rpm"),
        "calories_kcal": summary.get("calories_kcal"),
        "avg_temperature_c": summary.get("avg_temperature_c"),
        "aerobic_training_effect": _number(
            summary.get("aerobic_training_effect"), 1),
        "anaerobic_training_effect": _number(
            summary.get("anaerobic_training_effect"), 1),
        "balance_right_pct": _number(summary.get("balance_right_pct"), 2),
        "time_in_hr_zone_s": zone_times(summary.get("time_in_hr_zone_s")),
        "time_in_power_zone_s": zone_times(
            summary.get("time_in_power_zone_s")),
    }


def _series(activity: ParsedActivity) -> dict:
    records = activity.records
    series = {"fields": ["t_s"],
              "t_s": [_offset_s(r.t, activity.start) for r in records]}
    for name, attribute, digits in SERIES_COLUMNS:
        values = [getattr(r, attribute) for r in records]
        if all(v is None for v in values):
            continue
        if digits is not None:
            values = [None if v is None else _number(float(v), digits)
                      for v in values]
        series["fields"].append(name)
        series[name] = values
    return series


def build_document(
    activity: ParsedActivity,
    timeline: Timeline,
    metrics: Metrics,
    *,
    file_name: str,
    sha256: str,
    size_bytes: int,
    generated_at: datetime,
) -> dict:
    session = activity.session
    start = activity.start
    gps_fraction = metrics.summary["coverage"]["gps_fraction"]
    first_position = next(
        ([_number(r.lat, 6), _number(r.lon, 6)]
         for r in activity.records if r.lat is not None), None)

    document = {
        "schema_version": SCHEMA_VERSION,
        "id": activity_id(file_name),
        "source": {
            "file": file_name,
            "sha256": sha256,
            "size_bytes": size_bytes,
            "checksum_ok": activity.checksum_ok,
            "generated_at": utc_text(generated_at),
            "generator": GENERATOR,
            "sdk": sdk_version(),
            "compute_version": COMPUTE_VERSION,
        },
        "activity": {
            "sport": activity.sport,
            "sub_sport": activity.sub_sport,
            "profile_name": activity.profile_name,
            "indoor": is_indoor(activity.sub_sport, gps_fraction),
            "start_time_utc": utc_text(start),
            "start_time_local": local_text(start, activity.utc_offset_s),
            "utc_offset_s": activity.utc_offset_s,
            "elapsed_time_s": _number(session.get("total_elapsed_time")),
            "timer_time_s": _number(session.get("total_timer_time")),
            "moving_time_s": metrics.moving_time_s,
            "distance_m": _number(session.get("total_distance"), 1),
            "ascent_m": _whole(session.get("total_ascent")),
            "descent_m": _whole(session.get("total_descent")),
            "start_position": first_position,
        },
        "devices": _devices(activity, metrics),
        "device_settings": _device_settings(activity.device_settings),
        "device_summary": _device_summary(activity.device_summary),
        "summary": metrics.summary,
        "best_efforts": metrics.best_efforts,
        "histograms": metrics.histograms,
        "flags": list(metrics.flags),
        "laps": [
            {
                "start_s": _offset_s(lap.start, start),
                "elapsed_time_s": _number(lap.elapsed_time_s),
                "timer_time_s": _number(lap.timer_time_s),
                "distance_m": _number(lap.distance_m, 1),
                "avg_hr": lap.avg_hr,
                "max_hr": lap.max_hr,
                "avg_power_w": lap.avg_power_w,
                "normalized_power_w": lap.normalized_power_w,
                "avg_cadence_rpm": lap.avg_cadence_rpm,
                "ascent_m": lap.ascent_m,
                "descent_m": lap.descent_m,
                "trigger": lap.trigger,
            }
            for lap in activity.laps
        ],
        "pauses": [
            {"start_s": _offset_s(a, start), "end_s": _offset_s(b, start)}
            for a, b in timeline.pauses
        ],
        "series": _series(activity),
    }
    assert list(document) == TOP_LEVEL_ORDER
    return document


def convert_bytes(
    data: bytes, file_name: str, generated_at: datetime | None = None
) -> dict:
    """The JSON document for the bytes of one FIT activity file."""
    import hashlib

    from fitzones.fitreader import read_activity
    from fitzones.metrics import compute_metrics
    from fitzones.timeline import build_timeline

    activity = read_activity(data)
    timeline = build_timeline(activity.records, activity.timer_events)
    metrics = compute_metrics(activity, timeline)
    return build_document(
        activity, timeline, metrics,
        file_name=file_name,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        generated_at=generated_at or datetime.now(timezone.utc),
    )

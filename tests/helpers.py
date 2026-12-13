"""Shortcuts for building parsed activities without going through a file."""

from __future__ import annotations

from datetime import timedelta

import fitbuilder as fb
from fitzones.model import ParsedActivity, Record, Sensor
from fitzones.timeline import build_timeline

STRAP = Sensor(type="heart_rate", manufacturer="wahoo_fitness", product="1",
               serial_number=55, connection="antplus")
POWER_METER = Sensor(type="bike_power", manufacturer="garmin",
                     product="vector_3", serial_number=77,
                     connection="antplus")

DEFAULT_SETTINGS = {
    "weight_kg": 70.0, "resting_hr": 50, "max_hr": 180, "threshold_hr": 160,
    "ftp_w": 200, "hr_zone_bounds": [80, 100, 120, 140, 160, 180],
    "power_zone_bounds": [0, 110, 150, 180, 210, 240, 300, 300],
}


def make_records(offsets, **columns) -> list[Record]:
    """Records at the given second offsets; columns as in fitbuilder.records."""
    out = []
    for i, offset in enumerate(offsets):
        values = {}
        for name, column in columns.items():
            if callable(column):
                values[name] = column(i)
            elif isinstance(column, (list, tuple)):
                values[name] = column[i]
            else:
                values[name] = column
        out.append(Record(t=fb.T0 + timedelta(seconds=offset), **values))
    return out


def make_activity(records: list[Record], **overrides) -> ParsedActivity:
    span = (records[-1].t - records[0].t).total_seconds() if records else 0
    fields = dict(
        checksum_ok=True,
        session_count=1,
        session={"total_timer_time": span, "total_elapsed_time": span},
        sport="cycling",
        sub_sport="gravel_cycling",
        profile_name="Gravel",
        start=records[0].t if records else fb.T0,
        utc_offset_s=3600,
        recorder={"manufacturer": "garmin", "product": "edge_530",
                  "software_version": 1.5, "serial_number": 123456},
        sensors=[STRAP, POWER_METER],
        has_wrist_hr=False,
        device_settings=dict(DEFAULT_SETTINGS),
        device_summary={},
        records=records,
        laps=[],
        timer_events=[],
    )
    fields.update(overrides)
    return ParsedActivity(**fields)


def metrics_for(records: list[Record], **overrides):
    from fitzones.metrics import compute_metrics

    activity = make_activity(records, **overrides)
    timeline = build_timeline(activity.records, activity.timer_events)
    return compute_metrics(activity, timeline)

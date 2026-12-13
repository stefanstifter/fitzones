"""Builds small synthetic FIT activity files with the official SDK's encoder.

All values are invented. The defaults describe a short gravel ride recorded
once per second with heart rate and power.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from garmin_fit_sdk import Encoder, Profile

MESG = Profile["mesg_num"]
FIT_EPOCH_S = 631065600
T0 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)

HR_BOUNDS = [80, 100, 120, 140, 160, 180]
POWER_BOUNDS = [0, 110, 150, 180, 210, 240, 300, 300]

HR_STRAP = {"manufacturer": "wahoo_fitness", "product": 1, "device_type": 120,
            "source_type": "antplus", "serial_number": 55}
POWER_METER = {"manufacturer": "garmin", "product": 2787, "device_type": 11,
               "source_type": "antplus", "serial_number": 77}
WRIST_HR = {"device_type": 10, "source_type": "local"}

_UNSET = object()


def semicircles(degrees: float) -> int:
    return int(round(degrees * 2**31 / 180))


def records(offsets, start: datetime = T0, **columns) -> list[dict]:
    """Record messages at the given second offsets.

    Each column is a constant, a list with one value per record, or a function
    of the record number. ``None`` leaves the field out of that record.
    """
    offsets = list(offsets)
    out = []
    for i, offset in enumerate(offsets):
        message = {"timestamp": start + timedelta(seconds=offset)}
        for name, column in columns.items():
            if callable(column):
                value = column(i)
            elif isinstance(column, (list, tuple)):
                value = column[i]
            else:
                value = column
            if value is not None:
                message[name] = value
        out.append(message)
    return out


def default_records(seconds: int = 60, start: datetime = T0) -> list[dict]:
    return records(
        range(seconds), start=start,
        heart_rate=lambda i: 120 + i % 10,
        power=lambda i: 200 + (i % 5) * 10,
        cadence=90,
        enhanced_speed=6.0,
        enhanced_altitude=lambda i: 300 + i * 0.2,
        distance=lambda i: 6.0 * i,
        position_lat=lambda i: semicircles(10.0 + i * 1e-5),
        position_long=lambda i: semicircles(20.0 + i * 1e-5),
        temperature=12,
    )


def build_activity(
    record_messages: list[dict] | None = None,
    *,
    start: datetime = T0,
    timer_events=_UNSET,
    sport: str = "cycling",
    sub_sport: str = "gravel_cycling",
    profile_name: str | None = "Gravel",
    session=_UNSET,
    sessions: int = 1,
    laps: list[dict] | None = None,
    sensors: list[dict] | None = None,
    wrist_hr: bool = False,
    utc_offset_s: int | None = 3600,
    time_in_zone=_UNSET,
    zones_target=_UNSET,
    user_profile=_UNSET,
    file_type: str = "activity",
    recorder_product: int = 3121,
) -> bytes:
    """The bytes of a FIT file.

    ``timer_events`` is a list of (second offset, event type) pairs; by default
    the timer starts at the first record and stops at the last. ``session`` is
    a dict of extra or overriding session fields, or ``None`` for no session.
    """
    if record_messages is None:
        record_messages = default_records(start=start)
    first = record_messages[0]["timestamp"] if record_messages else start
    last = record_messages[-1]["timestamp"] if record_messages else start
    elapsed = (last - start).total_seconds()

    encoder = Encoder()
    encoder.on_mesg(MESG["FILE_ID"], {
        "type": file_type, "manufacturer": "garmin",
        "product": recorder_product, "serial_number": 123456,
        "time_created": start,
    })
    encoder.on_mesg(MESG["DEVICE_INFO"], {
        "timestamp": start, "device_index": "creator",
        "manufacturer": "garmin", "product": recorder_product,
        "software_version": 1.5, "serial_number": 123456,
        "source_type": "local",
    })
    index = 1
    if wrist_hr:
        encoder.on_mesg(MESG["DEVICE_INFO"], {
            "timestamp": start, "device_index": index, **WRIST_HR})
        index += 1
    for sensor in sensors or []:
        encoder.on_mesg(MESG["DEVICE_INFO"], {
            "timestamp": start, "device_index": index, **sensor})
        index += 1

    if user_profile is _UNSET:
        user_profile = {"weight": 70.0, "resting_heart_rate": 50}
    if user_profile is not None:
        encoder.on_mesg(MESG["USER_PROFILE"], user_profile)
    if zones_target is _UNSET:
        zones_target = {"functional_threshold_power": 200,
                        "max_heart_rate": 180, "threshold_heart_rate": 160}
    if zones_target is not None:
        encoder.on_mesg(MESG["ZONES_TARGET"], zones_target)
    encoder.on_mesg(MESG["SPORT"], {
        "sport": sport, "sub_sport": sub_sport,
        **({"name": profile_name} if profile_name else {}),
    })

    if timer_events is _UNSET:
        timer_events = [((first - start).total_seconds(), "start"),
                        (elapsed, "stop_all")]
    events = [(start + timedelta(seconds=offset), kind)
              for offset, kind in (timer_events or [])]

    # Events and records are written in time order, as a device does.
    stream = [(t, 0, ("event", kind)) for t, kind in events]
    stream += [(message["timestamp"], 1, ("record", message))
               for message in record_messages]
    stream.sort(key=lambda item: (item[0], item[1]))
    for t, _, (kind, payload) in stream:
        if kind == "event":
            encoder.on_mesg(MESG["EVENT"], {
                "timestamp": t, "event": "timer", "event_type": payload})
        else:
            encoder.on_mesg(MESG["RECORD"], payload)

    for lap in laps or []:
        encoder.on_mesg(MESG["LAP"], {"timestamp": last, **lap})

    if time_in_zone is _UNSET:
        time_in_zone = {
            "time_in_hr_zone": [0.0, 0.0, 10.0, 50.0, 0.0, 0.0, 0.0],
            "hr_zone_high_boundary": HR_BOUNDS,
            "time_in_power_zone": [0.0, 0.0, 12.0, 36.0, 12.0, 0.0, 0.0,
                                   0.0, 0.0, 0.0],
            "power_zone_high_boundary": POWER_BOUNDS,
            "max_heart_rate": 180, "threshold_heart_rate": 160,
            "functional_threshold_power": 200,
        }
    if time_in_zone is not None:
        encoder.on_mesg(MESG["TIME_IN_ZONE"], {
            "timestamp": last, "reference_mesg": "session",
            "reference_index": 0, **time_in_zone})

    if session is not None:
        fields = {
            "timestamp": last, "start_time": start,
            "sport": sport, "sub_sport": sub_sport,
            "total_elapsed_time": elapsed, "total_timer_time": elapsed,
            "total_distance": 354.0, "total_ascent": 12, "total_descent": 3,
            **({"sport_profile_name": profile_name} if profile_name else {}),
        }
        if session is not _UNSET:
            fields.update(session)
        fields = {k: v for k, v in fields.items() if v is not None}
        for _ in range(sessions):
            encoder.on_mesg(MESG["SESSION"], fields)

    activity = {"timestamp": last, "total_timer_time": elapsed,
                "num_sessions": sessions, "type": "manual",
                "event": "activity", "event_type": "stop"}
    if utc_offset_s is not None:
        activity["local_timestamp"] = (
            int(last.timestamp()) - FIT_EPOCH_S + utc_offset_s)
    encoder.on_mesg(MESG["ACTIVITY"], activity)
    return bytes(encoder.close())

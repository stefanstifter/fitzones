"""FIT bytes -> ParsedActivity.

The only module that imports the Garmin FIT SDK.
"""

from __future__ import annotations

from datetime import datetime, timezone
from importlib import metadata

from garmin_fit_sdk import Decoder, Stream

from fitzones.model import Lap, ParsedActivity, Record, Sensor, TimerEvent

FIT_EPOCH_S = 631065600  # 1989-12-31T00:00:00Z
SEMICIRCLE_TO_DEG = 180.0 / 2**31
OFFSET_STEP_S = 900


class FitReadError(Exception):
    """The bytes could not be decoded as a FIT file."""


class NotAnActivity(Exception):
    """A valid FIT file that is not an activity recording."""


def sdk_version() -> str:
    try:
        return f"garmin-fit-sdk {metadata.version('garmin-fit-sdk')}"
    except metadata.PackageNotFoundError:  # pragma: no cover
        return "garmin-fit-sdk unknown"


def _num(value):
    """A plain number, or None for anything else (including bool)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    return None


def _int(value) -> int | None:
    number = _num(value)
    return None if number is None else int(round(number))


def _text(value) -> str | None:
    if value is None:
        return None
    return str(value)


def _utc(value) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _first(messages: dict, key: str) -> dict:
    items = messages.get(key) or []
    return items[0] if items else {}


def _product(message: dict) -> str | None:
    for key in ("garmin_product", "product_name", "product"):
        value = message.get(key)
        if value is not None:
            return str(value)
    return None


def decode_right_balance_record(value) -> int | None:
    """Record field: bit 7 marks the value as the right leg's share."""
    number = _num(value)
    if number is None:
        return None
    number = int(number)
    if number & 0x80:
        return number & 0x7F
    return None


def decode_right_balance_session(value) -> float | None:
    """Session field: bit 15 marks right, low 14 bits are percent * 100."""
    number = _num(value)
    if number is None:
        return None
    number = int(number)
    if number & 0x8000:
        return (number & 0x3FFF) / 100
    return None


def _trim(values) -> list | None:
    """A list without its trailing empty entries, or None."""
    if not isinstance(values, (list, tuple)):
        return None
    items = list(values)
    while items and items[-1] is None:
        items.pop()
    return items or None


def _record(message: dict) -> Record | None:
    t = _utc(message.get("timestamp"))
    if t is None:
        return None
    speed = _num(message.get("enhanced_speed"))
    if speed is None:
        speed = _num(message.get("speed"))
    altitude = _num(message.get("enhanced_altitude"))
    if altitude is None:
        altitude = _num(message.get("altitude"))
    lat = _num(message.get("position_lat"))
    lon = _num(message.get("position_long"))
    if lat is None or lon is None:
        lat = lon = None
    else:
        lat *= SEMICIRCLE_TO_DEG
        lon *= SEMICIRCLE_TO_DEG
    return Record(
        t=t.replace(microsecond=0),
        hr=_int(message.get("heart_rate")),
        power_w=_int(message.get("power")),
        cadence_rpm=_int(message.get("cadence")),
        speed_mps=speed,
        altitude_m=altitude,
        distance_m=_num(message.get("distance")),
        lat=lat,
        lon=lon,
        temperature_c=_int(message.get("temperature")),
        respiration_rate=_num(message.get("enhanced_respiration_rate")),
        balance_right_pct=decode_right_balance_record(
            message.get("left_right_balance")),
    )


def _records(messages: dict) -> list[Record]:
    by_second: dict[datetime, Record] = {}
    for message in messages.get("record_mesgs") or []:
        record = _record(message)
        if record is not None:
            by_second[record.t] = record  # the last one of a second wins
    return [by_second[t] for t in sorted(by_second)]


def _lap(message: dict) -> Lap | None:
    start = _utc(message.get("start_time"))
    if start is None:
        return None
    return Lap(
        start=start,
        elapsed_time_s=_num(message.get("total_elapsed_time")),
        timer_time_s=_num(message.get("total_timer_time")),
        distance_m=_num(message.get("total_distance")),
        avg_hr=_int(message.get("avg_heart_rate")),
        max_hr=_int(message.get("max_heart_rate")),
        avg_power_w=_int(message.get("avg_power")),
        normalized_power_w=_int(message.get("normalized_power")),
        avg_cadence_rpm=_int(message.get("avg_cadence")),
        ascent_m=_int(message.get("total_ascent")),
        descent_m=_int(message.get("total_descent")),
        trigger=_text(message.get("lap_trigger")),
    )


def _timer_events(messages: dict) -> list[TimerEvent]:
    events = []
    for message in messages.get("event_mesgs") or []:
        if message.get("event") != "timer":
            continue
        t = _utc(message.get("timestamp"))
        kind = str(message.get("event_type"))
        if t is None:
            continue
        if kind == "start":
            events.append(TimerEvent(t=t, running=True))
        elif kind.startswith("stop"):
            events.append(TimerEvent(t=t, running=False))
    events.sort(key=lambda event: event.t)
    return events


def _sensors(messages: dict) -> tuple[list[Sensor], bool]:
    sensors: dict[tuple, Sensor] = {}
    has_wrist_hr = False
    for message in messages.get("device_info_mesgs") or []:
        source = _text(message.get("source_type"))
        if source == "local" or source is None:
            if str(message.get("local_device_type")) == "whr":
                has_wrist_hr = True
            continue
        kind = message.get("antplus_device_type")
        if kind is None:
            kind = message.get("ble_device_type")
        if kind is None:
            kind = message.get("device_type")
        if kind is None:
            continue
        sensor = Sensor(
            type=str(kind),
            manufacturer=_text(message.get("manufacturer")),
            product=_product(message),
            serial_number=_int(message.get("serial_number")),
            software_version=_num(message.get("software_version")),
            connection=source,
        )
        key = (sensor.type, sensor.manufacturer, sensor.product,
               sensor.serial_number)
        sensors.setdefault(key, sensor)
    ordered = sorted(
        sensors.values(),
        key=lambda s: (s.type, s.manufacturer or "", s.product or "",
                       s.serial_number or 0),
    )
    return ordered, has_wrist_hr


def _recorder(messages: dict) -> dict:
    file_id = _first(messages, "file_id_mesgs")
    creator = {}
    for message in messages.get("device_info_mesgs") or []:
        if str(message.get("device_index")) in ("creator", "0"):
            creator = message
            break
    return {
        "manufacturer": _text(file_id.get("manufacturer")
                              or creator.get("manufacturer")),
        "product": _product(file_id) or _product(creator),
        "software_version": _num(creator.get("software_version")),
        "serial_number": _int(file_id.get("serial_number")
                              or creator.get("serial_number")),
    }


def _session_time_in_zone(messages: dict) -> tuple[dict, dict]:
    """The session's time-in-zone message, and any message with boundaries."""
    session_tiz: dict = {}
    any_tiz: dict = {}
    for message in messages.get("time_in_zone_mesgs") or []:
        if not any_tiz and (_trim(message.get("hr_zone_high_boundary"))
                            or _trim(message.get("power_zone_high_boundary"))):
            any_tiz = message
        if str(message.get("reference_mesg")) == "session" and not session_tiz:
            session_tiz = message
    return session_tiz, any_tiz


def _positive(value) -> int | None:
    number = _int(value)
    return number if number else None


def _device_settings(messages: dict, session_tiz: dict, any_tiz: dict) -> dict:
    profile = _first(messages, "user_profile_mesgs")
    target = _first(messages, "zones_target_mesgs")
    bounds_from = session_tiz or any_tiz

    def setting(key: str):
        value = target.get(key)
        if value is None:
            value = bounds_from.get(key)
        return _positive(value)

    return {
        "weight_kg": _num(profile.get("weight")),
        "resting_hr": _positive(profile.get("resting_heart_rate")),
        "max_hr": setting("max_heart_rate"),
        "threshold_hr": setting("threshold_heart_rate"),
        "ftp_w": setting("functional_threshold_power"),
        "hr_zone_bounds": _trim(bounds_from.get("hr_zone_high_boundary")),
        "power_zone_bounds": _trim(bounds_from.get("power_zone_high_boundary")),
    }


def _zone_times(values) -> list | None:
    items = _trim(values)
    if items is None:
        return None
    return [0 if item is None else item for item in items]


def _device_summary(session: dict, session_tiz: dict) -> dict:
    work = _num(session.get("total_work"))
    return {
        "avg_hr": _int(session.get("avg_heart_rate")),
        "max_hr": _int(session.get("max_heart_rate")),
        "avg_power_w": _int(session.get("avg_power")),
        "max_power_w": _int(session.get("max_power")),
        "normalized_power_w": _int(session.get("normalized_power")),
        "intensity_factor": _num(session.get("intensity_factor")),
        "tss": _num(session.get("training_stress_score")),
        "work_kj": None if work is None else work / 1000,
        "avg_cadence_rpm": _int(session.get("avg_cadence")),
        "max_cadence_rpm": _int(session.get("max_cadence")),
        "calories_kcal": _int(session.get("total_calories")),
        "avg_temperature_c": _int(session.get("avg_temperature")),
        "aerobic_training_effect": _num(session.get("total_training_effect")),
        "anaerobic_training_effect": _num(
            session.get("total_anaerobic_training_effect")),
        "balance_right_pct": decode_right_balance_session(
            session.get("left_right_balance")),
        "time_in_hr_zone_s": _zone_times(session_tiz.get("time_in_hr_zone")),
        "time_in_power_zone_s": _zone_times(
            session_tiz.get("time_in_power_zone")),
    }


def _utc_offset_s(messages: dict) -> int | None:
    activity = _first(messages, "activity_mesgs")
    local = _num(activity.get("local_timestamp"))
    t = _utc(activity.get("timestamp"))
    if local is None or t is None:
        return None
    offset = local - (t.timestamp() - FIT_EPOCH_S)
    return int(round(offset / OFFSET_STEP_S)) * OFFSET_STEP_S


def _decode(data: bytes) -> tuple[dict, bool]:
    try:
        if not Decoder(Stream.from_byte_array(bytearray(data))).is_fit():
            raise FitReadError("not a FIT file")
        checksum_ok = bool(
            Decoder(Stream.from_byte_array(bytearray(data))).check_integrity())
        messages, errors = Decoder(Stream.from_byte_array(bytearray(data))).read(
            apply_scale_and_offset=True,
            convert_datetimes_to_dates=True,
            convert_types_to_strings=True,
            enable_crc_check=False,
            expand_sub_fields=True,
            expand_components=True,
            merge_heart_rates=True,
        )
    except FitReadError:
        raise
    except Exception as exc:  # the SDK raises plain exceptions
        raise FitReadError(f"{type(exc).__name__}: {exc}") from exc
    if errors:
        raise FitReadError("; ".join(str(error) for error in errors))
    return messages, checksum_ok


def read_activity(data: bytes) -> ParsedActivity:
    """Decode the bytes of one FIT activity file."""
    messages, checksum_ok = _decode(data)

    file_type = _first(messages, "file_id_mesgs").get("type")
    if file_type is not None and str(file_type) != "activity":
        raise NotAnActivity(f"file type is {file_type}")
    sessions = messages.get("session_mesgs") or []
    if not sessions:
        raise NotAnActivity("no session in the file")
    records = _records(messages)
    if not records:
        raise NotAnActivity("no records in the file")

    session = sessions[0]
    sport_message = _first(messages, "sport_mesgs")
    session_tiz, any_tiz = _session_time_in_zone(messages)
    sensors, has_wrist_hr = _sensors(messages)
    laps = [lap for lap in map(_lap, messages.get("lap_mesgs") or [])
            if lap is not None]
    laps.sort(key=lambda lap: lap.start)

    return ParsedActivity(
        checksum_ok=checksum_ok,
        session_count=len(sessions),
        session=session,
        sport=_text(session.get("sport") or sport_message.get("sport")),
        sub_sport=_text(session.get("sub_sport")
                        or sport_message.get("sub_sport")),
        profile_name=_text(session.get("sport_profile_name")
                           or sport_message.get("name")),
        start=_utc(session.get("start_time")) or records[0].t,
        utc_offset_s=_utc_offset_s(messages),
        recorder=_recorder(messages),
        sensors=sensors,
        has_wrist_hr=has_wrist_hr,
        device_settings=_device_settings(messages, session_tiz, any_tiz),
        device_summary=_device_summary(session, session_tiz),
        records=records,
        laps=laps,
        timer_events=_timer_events(messages),
    )

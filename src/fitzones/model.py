"""Data structures shared by the modules.

Times are timezone-aware UTC datetimes. ``None`` means "not in the file".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SourceInfo:
    name: str  # file name, or "archive.zip/member.fit"
    rel_path: str  # path relative to the source folder
    size_bytes: int
    mtime_ns: int
    sha256: str


@dataclass(frozen=True)
class Record:
    t: datetime
    hr: int | None = None
    power_w: int | None = None
    cadence_rpm: int | None = None
    speed_mps: float | None = None
    altitude_m: float | None = None
    distance_m: float | None = None
    lat: float | None = None  # degrees
    lon: float | None = None
    temperature_c: int | None = None
    respiration_rate: float | None = None
    balance_right_pct: int | None = None


@dataclass(frozen=True)
class Lap:
    start: datetime
    elapsed_time_s: float | None = None
    timer_time_s: float | None = None
    distance_m: float | None = None
    avg_hr: int | None = None
    max_hr: int | None = None
    avg_power_w: int | None = None
    normalized_power_w: int | None = None
    avg_cadence_rpm: int | None = None
    ascent_m: int | None = None
    descent_m: int | None = None
    trigger: str | None = None


@dataclass(frozen=True)
class Sensor:
    type: str  # "heart_rate", "bike_power", ...
    manufacturer: str | None = None
    product: str | None = None  # product name if known, else the number as text
    serial_number: int | None = None
    software_version: float | None = None
    connection: str | None = None  # "antplus", "bluetooth_low_energy", ...


@dataclass(frozen=True)
class TimerEvent:
    t: datetime
    running: bool  # True for start, False for every kind of stop


@dataclass(frozen=True)
class ParsedActivity:
    checksum_ok: bool
    session_count: int
    session: dict  # the first session message, SDK field names
    sport: str | None
    sub_sport: str | None
    profile_name: str | None
    start: datetime
    utc_offset_s: int | None
    recorder: dict  # manufacturer, product, software_version, serial_number
    sensors: list[Sensor]
    has_wrist_hr: bool
    device_settings: dict
    device_summary: dict
    records: list[Record]  # sorted by t, one per second at most
    laps: list[Lap]
    timer_events: list[TimerEvent]


@dataclass(frozen=True)
class Timeline:
    active: list[tuple[datetime, datetime]]  # timer-running intervals
    pauses: list[tuple[datetime, datetime]]
    durations_s: list[float]  # one per record
    gap_s: float
    stream_idx: list[int | None]  # 1 Hz stream: record index per active second


@dataclass(frozen=True)
class Metrics:
    summary: dict
    best_efforts: dict
    histograms: dict
    moving_time_s: float | None
    flags: list[str]

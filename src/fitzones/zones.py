"""Zone boundaries and time in zones from a histogram.

A boundary is the first value of the next zone: with the heart rate bounds
[80, 100, 120, 140, 160] a value of 120 already lies in zone 3.
"""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from fitzones.config import UsageError

ZONES_VERSION = 1
HR_BOUNDS = 5  # below Z1, Z1 .. Z5
POWER_BOUNDS = 6  # Z1 .. Z7


def time_in_zones(histogram: dict | None, bounds: list) -> list | None:
    """Seconds per slot; ``len(bounds) + 1`` slots.

    A value falls into slot k, where k is the number of bounds <= value.
    """
    if histogram is None:
        return None
    first = histogram.get("first_bpm", histogram.get("first_w", 0))
    step = histogram.get("bin_w", 1)
    slots = [0.0] * (len(bounds) + 1)
    for i, secs in enumerate(histogram["seconds"]):
        if secs:
            slots[bisect_right(bounds, first + i * step)] += secs
    return [int(s) if s == int(s) else round(s, 3) for s in slots]


def device_hr_bounds(settings: dict) -> list[int] | None:
    """The first five device boundaries; the sixth is max heart rate."""
    values = [b for b in (settings.get("hr_zone_bounds") or [])
              if b is not None]
    if len(values) < HR_BOUNDS:
        return None
    bounds = values[:HR_BOUNDS]
    if any(b <= a for a, b in zip(bounds, bounds[1:])):
        return None
    return bounds


def device_power_bounds(settings: dict) -> list[int] | None:
    """The device boundaries above 0 in strictly increasing order, six at most.

    Devices store them as [0, 110, 150, 180, 210, 240, 300, 300] or as
    [0, 110, 150, 180, 210, 240, 300, 4000].
    """
    bounds: list[int] = []
    for value in settings.get("power_zone_bounds") or []:
        if value is None or value <= 0:
            continue
        if bounds and value <= bounds[-1]:
            break
        bounds.append(value)
    if len(bounds) < POWER_BOUNDS:
        return None
    return bounds[:POWER_BOUNDS]


def round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


@dataclass(frozen=True)
class HrEntry:
    valid_from: date
    sport: str | None
    bounds: list[int]


@dataclass(frozen=True)
class PowerEntry:
    valid_from: date
    ftp_w: float
    percent_ftp: list[float]

    @property
    def bounds(self) -> list[int]:
        return [round_half_up(self.ftp_w * p / 100) for p in self.percent_ftp]


@dataclass(frozen=True)
class ZonesFile:
    hr: list[HrEntry]
    power: list[PowerEntry]

    def hr_bounds(self, day: date, sport: str | None) -> list[int] | None:
        """The entry valid on that day; one for the sport wins."""
        valid = [e for e in self.hr if e.valid_from <= day]
        specific = [e for e in valid if sport is not None and e.sport == sport]
        chosen = specific or [e for e in valid if e.sport is None]
        if not chosen:
            return None
        return max(chosen, key=lambda e: e.valid_from).bounds

    def power_entry(self, day: date) -> PowerEntry | None:
        valid = [e for e in self.power if e.valid_from <= day]
        return max(valid, key=lambda e: e.valid_from) if valid else None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _increasing(values, count: int) -> bool:
    return (isinstance(values, list) and len(values) == count
            and all(_is_number(v) for v in values)
            and all(b > a for a, b in zip(values, values[1:])))


def _valid_from(entry, where: str) -> date:
    if not isinstance(entry, dict):
        raise UsageError(f"{where}: must be an object")
    try:
        return date.fromisoformat(entry.get("valid_from"))
    except (TypeError, ValueError):
        raise UsageError(
            f"{where}: valid_from must be a date as YYYY-MM-DD") from None


def parse_zones(data, name: str = "zones file") -> ZonesFile:
    if not isinstance(data, dict):
        raise UsageError(f"{name}: must be a JSON object")
    if data.get("zones_version") != ZONES_VERSION:
        raise UsageError(f"{name}: zones_version must be {ZONES_VERSION}")
    hr, power = [], []
    for i, entry in enumerate(data.get("hr") or [], start=1):
        where = f"{name}: hr entry {i}"
        valid_from = _valid_from(entry, where)
        sport = entry.get("sport")
        if sport is not None and not isinstance(sport, str):
            raise UsageError(f"{where}: sport must be text or null")
        if not _increasing(entry.get("bounds"), HR_BOUNDS):
            raise UsageError(
                f"{where}: bounds must be {HR_BOUNDS} increasing numbers")
        hr.append(HrEntry(valid_from, sport, [int(b) for b in entry["bounds"]]))
    for i, entry in enumerate(data.get("power") or [], start=1):
        where = f"{name}: power entry {i}"
        valid_from = _valid_from(entry, where)
        ftp = entry.get("ftp_w")
        if not _is_number(ftp) or ftp <= 0:
            raise UsageError(f"{where}: ftp_w must be a positive number")
        if not _increasing(entry.get("percent_ftp"), POWER_BOUNDS):
            raise UsageError(
                f"{where}: percent_ftp must be {POWER_BOUNDS} increasing "
                "numbers")
        power.append(PowerEntry(valid_from, ftp, list(entry["percent_ftp"])))
    return ZonesFile(hr=hr, power=power)


def load_zones_file(path: Path) -> ZonesFile:
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc.strerror}") from exc
    except ValueError as exc:
        raise UsageError(f"{path} is not valid JSON: {exc}") from exc
    return parse_zones(data, str(path))

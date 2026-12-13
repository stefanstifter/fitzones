"""Histograms, normalized power, best efforts, summary numbers and flags.

Everything here follows from the FIT file alone; nothing depends on personal
thresholds. The constants are part of COMPUTE_VERSION.
"""

from __future__ import annotations

from fitzones.model import Metrics, ParsedActivity, Timeline

HR_MIN, HR_MAX = 30, 230
POWER_MAX_W = 2500

NP_WINDOW_S = 30
NP_MIN_STREAM_S = 300

BEST_EFFORT_DURATIONS_S = [
    1, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 5400, 7200,
    10800, 14400,
]
BEST_EFFORT_MAX_MISSING = 0.10

MOVING_SPEED_CYCLING_MPS = 1.33  # 4.8 km/h, as in version 1
MOVING_SPEED_OTHER_MPS = 0.5

INDOOR_SUB_SPORTS = {
    "indoor_cycling", "indoor_running", "indoor_rowing", "virtual_activity",
    "treadmill",
}

FLAGS = [
    "no_hr",
    "hr_partial",
    "hr_wrist",
    "power_partial",
    "power_spikes",
    "hr_out_of_range",
    "no_gps",
    "recording_gaps",
    "timer_mismatch",
    "timer_exceeds_elapsed",
    "checksum_failed",
    "multiple_sessions",
    "device_settings_missing",
]


def seconds(value: float) -> int | float:
    """Whole numbers stay whole; everything else keeps at most 3 decimals."""
    rounded = round(value, 3)
    return int(rounded) if rounded == int(rounded) else rounded


def valid_hr(value: int | None) -> int | None:
    if value is None or not HR_MIN <= value <= HR_MAX:
        return None
    return value


def valid_power(value: int | None) -> int | None:
    if value is None or not 0 <= value <= POWER_MAX_W:
        return None
    return value


def is_indoor(sub_sport: str | None, gps_fraction: float) -> bool:
    return sub_sport in INDOOR_SUB_SPORTS or gps_fraction == 0


def histogram(values: list[int | None], durations: list[float]) -> tuple[int, list[float]] | None:
    """Seconds per value as a dense array, with the value of its first slot."""
    totals: dict[int, float] = {}
    for value, duration in zip(values, durations):
        if value is not None and duration > 0:
            totals[value] = totals.get(value, 0.0) + duration
    if not totals:
        return None
    low, high = min(totals), max(totals)
    return low, [totals.get(v, 0.0) for v in range(low, high + 1)]


def weighted_mean(values: list, durations: list[float]) -> float | None:
    total = weight = 0.0
    for value, duration in zip(values, durations):
        if value is not None and duration > 0:
            total += value * duration
            weight += duration
    return total / weight if weight else None


def normalized_power(stream: list[int | None]) -> float | None:
    """30 s rolling mean, mean of the 4th powers, 4th root.

    Missing seconds count as 0 W. None below 300 s of stream.
    """
    n = len(stream)
    if n < NP_MIN_STREAM_S or all(v is None for v in stream):
        return None
    window = 0.0
    total = 0.0
    count = 0
    for i, value in enumerate(stream):
        window += value or 0
        if i >= NP_WINDOW_S:
            window -= stream[i - NP_WINDOW_S] or 0
        if i >= NP_WINDOW_S - 1:
            total += (window / NP_WINDOW_S) ** 4
            count += 1
    return (total / count) ** 0.25


def best_mean(
    stream: list[int | None], duration: int, missing_as_zero: bool
) -> float | None:
    """The highest mean over any window of ``duration`` seconds."""
    n = len(stream)
    if duration > n:
        return None
    max_missing = BEST_EFFORT_MAX_MISSING * duration
    total = 0.0
    valid = 0
    best = None
    for i, value in enumerate(stream):
        if value is not None:
            total += value
            valid += 1
        if i >= duration:
            old = stream[i - duration]
            if old is not None:
                total -= old
                valid -= 1
        if i >= duration - 1 and valid and duration - valid <= max_missing:
            mean = total / (duration if missing_as_zero else valid)
            if best is None or mean > best:
                best = mean
    return best


def best_efforts(
    hr_stream: list[int | None], power_stream: list[int | None]
) -> dict:
    def series(stream, missing_as_zero):
        if all(v is None for v in stream):
            return None
        out = []
        for duration in BEST_EFFORT_DURATIONS_S:
            value = best_mean(stream, duration, missing_as_zero)
            out.append(None if value is None else int(round(value)))
        return out

    return {
        "durations_s": list(BEST_EFFORT_DURATIONS_S),
        "power_w": series(power_stream, True),
        "hr": series(hr_stream, False),
    }


def _round(value: float | None, digits: int = 0):
    if value is None:
        return None
    return int(round(value)) if digits == 0 else round(value, digits)


def _half(hr: list[int | None], power: list[int | None]) -> dict:
    valid_hr_values = [v for v in hr if v is not None]
    valid_power_values = [v for v in power if v is not None]
    return {
        "avg_hr": _round(sum(valid_hr_values) / len(valid_hr_values))
        if valid_hr_values else None,
        "avg_w": _round(sum(valid_power_values) / len(valid_power_values))
        if valid_power_values else None,
        "normalized_w": _round(normalized_power(power)),
    }


def compute_metrics(activity: ParsedActivity, timeline: Timeline) -> Metrics:
    records = activity.records
    durations = timeline.durations_s
    timed_s = sum(durations)

    hr = [valid_hr(r.hr) for r in records]
    power = [valid_power(r.power_w) for r in records]

    def covered(values) -> float:
        return sum(d for v, d in zip(values, durations) if v is not None)

    def fraction(values) -> float:
        return round(covered(values) / timed_s, 3) if timed_s else 0.0

    hr_fraction = fraction(hr)
    power_fraction = fraction(power)
    gps_fraction = fraction([r.lat for r in records])

    # Histograms
    hr_hist = histogram(hr, durations)
    power_hist = histogram(power, durations)
    histograms = {
        "basis": "timer_time",
        "hr": None if hr_hist is None else {
            "first_bpm": hr_hist[0],
            "seconds": [seconds(s) for s in hr_hist[1]],
        },
        "power": None if power_hist is None else {
            "first_w": 0,
            "bin_w": 1,
            "seconds": [0] * power_hist[0] + [seconds(s) for s in power_hist[1]],
        },
    }

    # 1 Hz streams
    hr_stream = [None if i is None else hr[i] for i in timeline.stream_idx]
    power_stream = [None if i is None else power[i] for i in timeline.stream_idx]

    # Heart rate
    hr_values = [v for v in hr if v is not None]
    hr_summary = None
    if hr_values:
        hr_summary = {
            "avg": _round(weighted_mean(hr, durations)
                          or sum(hr_values) / len(hr_values)),
            "max": max(hr_values),
        }

    # Power
    power_values = [v for v in power if v is not None]
    power_summary = None
    if power_values:
        balance_total = balance_weight = 0.0
        for record, value, duration in zip(records, power, durations):
            if record.balance_right_pct is not None and value and duration > 0:
                balance_total += record.balance_right_pct * value * duration
                balance_weight += value * duration
        mean_power = weighted_mean(power, durations)
        power_summary = {
            "avg_w": _round(mean_power if mean_power is not None
                            else sum(power_values) / len(power_values)),
            "max_w": max(power_values),
            "normalized_w": _round(normalized_power(power_stream)),
            "work_kj": round(
                sum(v * d for v, d in zip(power, durations)
                    if v is not None) / 1000, 1),
            "coasting_s": seconds(
                sum(d for v, d in zip(power, durations) if v == 0)),
            "balance_right_pct": _round(balance_total / balance_weight, 1)
            if balance_weight else None,
        }

    # Cadence
    cadence = [r.cadence_rpm if r.cadence_rpm else None for r in records]
    cadence_values = [v for v in cadence if v is not None]
    cadence_summary = None
    if cadence_values:
        cadence_summary = {
            "avg_rpm": _round(weighted_mean(cadence, durations)
                              or sum(cadence_values) / len(cadence_values)),
            "max_rpm": max(cadence_values),
        }

    # Speed and moving time
    threshold = (MOVING_SPEED_CYCLING_MPS if activity.sport == "cycling"
                 else MOVING_SPEED_OTHER_MPS)
    speeds = [r.speed_mps for r in records]
    speed_values = [v for v in speeds if v is not None]
    moving_time_s = None
    speed_summary = None
    if speed_values:
        moving = [v if v is not None and v >= threshold else None
                  for v in speeds]
        moving_time_s = seconds(covered(moving))
        mean_moving = weighted_mean(moving, durations)
        speed_summary = {
            "avg_moving_kmh": _round(
                None if mean_moving is None else mean_moving * 3.6, 1),
            "max_kmh": round(max(speed_values) * 3.6, 1),
        }

    # Temperature
    temperatures = [r.temperature_c for r in records]
    temperature_values = [v for v in temperatures if v is not None]
    temperature_summary = None
    if temperature_values:
        mean_temperature = weighted_mean(temperatures, durations)
        temperature_summary = {
            "avg_c": _round(
                mean_temperature if mean_temperature is not None
                else sum(temperature_values) / len(temperature_values), 1),
            "min_c": min(temperature_values),
            "max_c": max(temperature_values),
        }

    middle = len(hr_stream) // 2
    summary = {
        "coverage": {
            "timed_s": seconds(timed_s),
            "gap_s": seconds(timeline.gap_s),
            "hr_fraction": hr_fraction,
            "power_fraction": power_fraction,
            "gps_fraction": gps_fraction,
        },
        "hr": hr_summary,
        "power": power_summary,
        "cadence": cadence_summary,
        "speed": speed_summary,
        "temperature": temperature_summary,
        "first_half": _half(hr_stream[:middle], power_stream[:middle]),
        "second_half": _half(hr_stream[middle:], power_stream[middle:]),
    }

    # Flags
    session = activity.session
    timer = session.get("total_timer_time")
    elapsed = session.get("total_elapsed_time")
    if not isinstance(timer, (int, float)) or isinstance(timer, bool):
        timer = None
    if not isinstance(elapsed, (int, float)) or isinstance(elapsed, bool):
        elapsed = None
    reference = timer if timer else timed_s + timeline.gap_s
    has_hr_sensor = any(s.type == "heart_rate" for s in activity.sensors)
    settings = activity.device_settings

    conditions = {
        "no_hr": not hr_values,
        "hr_partial": 0 < hr_fraction < 0.9,
        "hr_wrist": bool(hr_values) and not has_hr_sensor
        and activity.has_wrist_hr,
        "power_partial": 0 < power_fraction < 0.9,
        "power_spikes": any(
            r.power_w is not None and r.power_w > POWER_MAX_W
            for r in records),
        "hr_out_of_range": any(
            r.hr is not None and not HR_MIN <= r.hr <= HR_MAX
            for r in records),
        "no_gps": gps_fraction < 0.1
        and not is_indoor(activity.sub_sport, gps_fraction),
        "recording_gaps": timeline.gap_s > 60
        or (reference > 0 and timeline.gap_s > 0.02 * reference),
        "timer_mismatch": timer is not None
        and abs(timed_s + timeline.gap_s - timer) > 30
        and abs(timed_s + timeline.gap_s - timer) > 0.02 * timer,
        "timer_exceeds_elapsed": timer is not None and elapsed is not None
        and timer > elapsed + 1,
        "checksum_failed": not activity.checksum_ok,
        "multiple_sessions": activity.session_count > 1,
        "device_settings_missing": settings.get("hr_zone_bounds") is None
        and settings.get("power_zone_bounds") is None,
    }
    flags = [flag for flag in FLAGS if conditions[flag]]

    return Metrics(
        summary=summary,
        best_efforts=best_efforts(hr_stream, power_stream),
        histograms=histograms,
        moving_time_s=moving_time_s,
        flags=flags,
    )

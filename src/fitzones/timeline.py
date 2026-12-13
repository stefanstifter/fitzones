"""Timer intervals, pauses, sample durations and the 1 Hz stream.

The constants here are part of COMPUTE_VERSION.
"""

from __future__ import annotations

from datetime import datetime

from fitzones.model import Record, Timeline, TimerEvent

# A record that follows its predecessor by more than this many timer-running
# seconds does not stand for that time; the time counts as a gap.
#
# Watches with "smart recording" write a record only when something changes,
# so steps of 10 to 60 s are normal there and Garmin's own time in zones
# counts them. A limit of 10 s would throw that time away. With 120 s the
# result comes close to Garmin's, and a higher limit brings no further gain.
MAX_GAP_S = 120


def active_intervals(
    records: list[Record], events: list[TimerEvent]
) -> list[tuple[datetime, datetime]]:
    """The intervals in which the timer was running."""
    if not records:
        return []
    first, last = records[0].t, records[-1].t
    if not events:
        return [(first, last)] if last > first else []

    intervals = []
    # A file that begins with a stop was running since its first record.
    open_since = None if events[0].running else min(first, events[0].t)
    for event in events:
        if event.running:
            if open_since is None:
                open_since = event.t
        elif open_since is not None:
            if event.t > open_since:
                intervals.append((open_since, event.t))
            open_since = None
    if open_since is not None and last > open_since:
        intervals.append((open_since, last))
    return intervals


def pauses_between(
    active: list[tuple[datetime, datetime]]
) -> list[tuple[datetime, datetime]]:
    return [
        (end, next_start)
        for (_, end), (next_start, _) in zip(active, active[1:])
        if next_start > end
    ]


def _overlap_s(
    start: datetime, end: datetime, active: list[tuple[datetime, datetime]]
) -> float:
    total = 0.0
    for a, b in active:
        if b <= start:
            continue
        if a >= end:
            break
        total += (min(b, end) - max(a, start)).total_seconds()
    return total


def build_timeline(records: list[Record], events: list[TimerEvent]) -> Timeline:
    """Give every record the timer-running time it stands for.

    Record ``i`` stands for the time since record ``i-1``; the first record
    stands for nothing.
    """
    active = active_intervals(records, events)
    durations = [0.0] * len(records)
    stream: list[int | None] = []
    gap_s = 0.0
    for i in range(1, len(records)):
        seconds = _overlap_s(records[i - 1].t, records[i].t, active)
        if seconds <= 0:
            continue
        whole = int(round(seconds))
        if seconds > MAX_GAP_S:
            gap_s += seconds
            stream.extend([None] * whole)
        else:
            durations[i] = seconds
            stream.extend([i] * whole)
    return Timeline(
        active=active,
        pauses=pauses_between(active),
        durations_s=durations,
        gap_s=gap_s,
        stream_idx=stream,
    )

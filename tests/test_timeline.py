from datetime import timedelta

import fitbuilder as fb
from fitzones.model import Record, TimerEvent
from fitzones.timeline import MAX_GAP_S, build_timeline


def recs(offsets):
    return [Record(t=fb.T0 + timedelta(seconds=o), hr=100 + i)
            for i, o in enumerate(offsets)]


def events(*pairs):
    return [TimerEvent(t=fb.T0 + timedelta(seconds=o), running=r)
            for o, r in pairs]


def offsets(intervals):
    return [((a - fb.T0).total_seconds(), (b - fb.T0).total_seconds())
            for a, b in intervals]


def test_without_timer_events_everything_between_the_records_is_active():
    timeline = build_timeline(recs(range(5)), [])
    assert offsets(timeline.active) == [(0, 4)]
    assert timeline.pauses == []
    assert timeline.durations_s == [0, 1, 1, 1, 1]
    assert timeline.gap_s == 0
    assert timeline.stream_idx == [1, 2, 3, 4]


def test_first_record_stands_for_nothing():
    timeline = build_timeline(recs([0, 1]), events((0, True), (1, False)))
    assert timeline.durations_s == [0, 1]


def test_one_pause():
    timeline = build_timeline(
        recs([0, 1, 2, 3, 20, 21, 22]),
        events((0, True), (3, False), (19, True), (22, False)),
    )
    assert offsets(timeline.active) == [(0, 3), (19, 22)]
    assert offsets(timeline.pauses) == [(3, 19)]
    # The record at 20 s stands for the one running second since the resume.
    assert timeline.durations_s == [0, 1, 1, 1, 1, 1, 1]
    assert timeline.gap_s == 0


def test_records_inside_a_pause_get_nothing():
    timeline = build_timeline(
        recs([0, 1, 2, 5, 8, 10, 11]),
        events((0, True), (2, False), (10, True), (11, False)),
    )
    assert timeline.durations_s == [0, 1, 1, 0, 0, 0, 1]


def test_pause_at_the_very_end():
    timeline = build_timeline(
        recs([0, 1, 2, 3]),
        events((0, True), (2, False), (2, False)),
    )
    assert offsets(timeline.active) == [(0, 2)]
    assert timeline.pauses == []
    assert timeline.durations_s == [0, 1, 1, 0]


def test_start_without_stop_runs_to_the_last_record():
    timeline = build_timeline(recs(range(4)), events((0, True)))
    assert offsets(timeline.active) == [(0, 3)]
    assert sum(timeline.durations_s) == 3


def test_file_beginning_with_a_stop_was_running_from_the_first_record():
    timeline = build_timeline(
        recs(range(6)), events((2, False), (4, True), (5, False)))
    assert offsets(timeline.active) == [(0, 2), (4, 5)]
    assert timeline.durations_s == [0, 1, 1, 0, 0, 1]


def test_repeated_starts_and_stops_are_harmless():
    timeline = build_timeline(
        recs(range(6)),
        events((0, True), (1, True), (3, False), (3, False), (4, True),
               (5, False)),
    )
    assert offsets(timeline.active) == [(0, 3), (4, 5)]


def test_sparse_recording_of_a_watch_is_not_a_gap():
    # Smart recording writes a record only when something changes.
    timeline = build_timeline(recs([0, 15, 60, 61]), [])
    assert timeline.durations_s == [0, 15, 45, 1]
    assert timeline.gap_s == 0


def test_irregular_recording():
    timeline = build_timeline(recs([0, 1, 3, 8, 12, 13]), [])
    assert timeline.durations_s == [0, 1, 2, 5, 4, 1]
    assert timeline.stream_idx == [1, 2, 2, 3, 3, 3, 3, 3, 4, 4, 4, 4, 5]


def test_gap_at_the_limit_still_counts():
    timeline = build_timeline(recs([0, MAX_GAP_S]), [])
    assert timeline.durations_s == [0, MAX_GAP_S]
    assert timeline.gap_s == 0


def test_gap_above_the_limit_counts_for_no_record():
    after = 1 + MAX_GAP_S + 1
    timeline = build_timeline(recs([0, 1, after, after + 1]), [])
    assert timeline.durations_s == [0, 1, 0, 1]
    assert timeline.gap_s == MAX_GAP_S + 1
    assert timeline.stream_idx == [1] + [None] * (MAX_GAP_S + 1) + [3]


def test_long_step_across_a_pause_is_not_a_gap():
    # 500 s between the records, but only 2 s of them with the timer running.
    timeline = build_timeline(
        recs([0, 1, 501]),
        events((0, True), (2, False), (500, True), (501, False)),
    )
    assert timeline.durations_s == [0, 1, 2]
    assert timeline.gap_s == 0


def test_stream_length_equals_durations_plus_gaps():
    timeline = build_timeline(
        recs([0, 1, 2, 4, 30, 31, 400, 401]),
        events((0, True), (4, False), (29, True), (401, False)),
    )
    assert timeline.gap_s == 369
    assert len(timeline.stream_idx) == sum(timeline.durations_s) + timeline.gap_s


def test_stream_is_stitched_across_a_pause():
    timeline = build_timeline(
        recs([0, 1, 2, 50, 51]),
        events((0, True), (2, False), (49, True), (51, False)),
    )
    assert timeline.stream_idx == [1, 2, 3, 4]


def test_single_record():
    timeline = build_timeline(recs([0]), events((0, True), (0, False)))
    assert timeline.active == []
    assert timeline.durations_s == [0]
    assert timeline.stream_idx == []


def test_no_records():
    timeline = build_timeline([], [])
    assert timeline.active == []
    assert timeline.durations_s == []

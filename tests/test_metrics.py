import pytest

from fitzones.metrics import (
    BEST_EFFORT_DURATIONS_S,
    FLAGS,
    best_mean,
    histogram,
    normalized_power,
    seconds,
)
from helpers import make_records, metrics_for

GPS = dict(lat=10.0, lon=20.0)


def steady(n=601, **columns):
    base = dict(hr=120, power_w=200, speed_mps=6.0, **GPS)
    base.update(columns)
    return make_records(range(n), **base)


# --- small helpers -------------------------------------------------------

def test_seconds_keeps_whole_numbers_whole():
    assert seconds(12.0) == 12 and isinstance(seconds(12.0), int)
    assert seconds(12.3456) == 12.346
    assert seconds(0.0) == 0


def test_histogram_is_dense_between_lowest_and_highest():
    assert histogram([100, 103, 100, None], [1, 2, 3, 4]) == (100, [4, 0, 0, 2])


def test_histogram_ignores_records_without_duration():
    assert histogram([100, 90], [0, 5]) == (90, [5])


def test_histogram_without_values():
    assert histogram([None, None], [1, 1]) is None


# --- histograms ----------------------------------------------------------

def test_histogram_sums_equal_the_timed_seconds_with_a_value():
    records = make_records(
        [0, 1, 3, 8, 9], hr=[100, 100, 110, None, 120],
        power_w=[0, 150, 150, 300, None], **GPS)
    m = metrics_for(records)
    assert m.summary["coverage"]["timed_s"] == 9
    assert sum(m.histograms["hr"]["seconds"]) == 4  # 1 + 2 + 1, not the 5 s gap in values
    assert sum(m.histograms["power"]["seconds"]) == 8
    assert m.histograms["hr"] == {"first_bpm": 100,
                                  "seconds": [1] + [0] * 9 + [2] + [0] * 9 + [1]}
    assert m.histograms["basis"] == "timer_time"


def test_power_histogram_starts_at_zero_watts():
    m = metrics_for(make_records(range(4), power_w=[3, 3, 5, 5], **GPS))
    assert m.histograms["power"] == {
        "first_w": 0, "bin_w": 1, "seconds": [0, 0, 0, 1, 0, 2]}


def test_histograms_are_null_without_values():
    m = metrics_for(make_records(range(5), speed_mps=5.0, **GPS))
    assert m.histograms["hr"] is None
    assert m.histograms["power"] is None
    assert m.summary["hr"] is None
    assert m.summary["power"] is None


def test_out_of_range_values_are_excluded_and_flagged():
    records = make_records(
        range(5), hr=[120, 250, 20, 120, 120],
        power_w=[200, 200, 9000, 200, 200], **GPS)
    m = metrics_for(records)
    assert m.histograms["hr"] == {"first_bpm": 120, "seconds": [2]}
    assert m.histograms["power"]["seconds"][200] == 3
    assert len(m.histograms["power"]["seconds"]) == 201
    assert m.summary["hr"]["max"] == 120
    assert m.summary["power"]["max_w"] == 200
    assert "hr_out_of_range" in m.flags
    assert "power_spikes" in m.flags


# --- summary -------------------------------------------------------------

def test_averages_are_weighted_by_duration():
    # 1 s at 100, then 9 s at 200.
    records = make_records([0, 1, 10], hr=[90, 100, 200], power_w=[0, 100, 200],
                           **GPS)
    m = metrics_for(records)
    assert m.summary["hr"]["avg"] == 190
    assert m.summary["power"]["avg_w"] == 190
    assert m.summary["hr"]["max"] == 200


def test_coverage_fractions():
    records = make_records(
        range(11), hr=[100] * 6 + [None] * 5, power_w=200,
        lat=[10.0] * 11, lon=[20.0] * 11)
    m = metrics_for(records)
    coverage = m.summary["coverage"]
    assert coverage["timed_s"] == 10
    assert coverage["gap_s"] == 0
    assert coverage["hr_fraction"] == 0.5
    assert coverage["power_fraction"] == 1.0
    assert coverage["gps_fraction"] == 1.0


def test_work_and_coasting():
    records = make_records(range(11), power_w=[0] * 5 + [300] * 6, **GPS)
    power = metrics_for(records).summary["power"]
    assert power["coasting_s"] == 4  # the first record stands for nothing
    assert power["work_kj"] == 1.8
    assert power["avg_w"] == 180


def test_cadence_ignores_zeros():
    records = make_records(range(5), cadence_rpm=[0, 80, 0, 100, 0], **GPS)
    cadence = metrics_for(records).summary["cadence"]
    assert cadence == {"avg_rpm": 90, "max_rpm": 100}


def test_temperature():
    records = make_records(range(4), temperature_c=[10, 10, 12, 14], **GPS)
    assert metrics_for(records).summary["temperature"] == {
        "avg_c": 12.0, "min_c": 10, "max_c": 14}


def test_balance_is_weighted_by_power():
    records = make_records(
        range(4), power_w=[0, 100, 300, 0],
        balance_right_pct=[None, 60, 40, 50], **GPS)
    assert metrics_for(records).summary["power"]["balance_right_pct"] == 45.0


def test_balance_without_data_is_null():
    assert metrics_for(steady(10)).summary["power"]["balance_right_pct"] is None


# --- moving time ---------------------------------------------------------

def test_moving_time_for_cycling_uses_the_old_threshold():
    records = make_records(range(7), speed_mps=[0, 1.0, 1.32, 1.33, 5, 0, 5],
                           **GPS)
    m = metrics_for(records)
    assert m.moving_time_s == 3
    assert m.summary["speed"]["max_kmh"] == 18.0
    assert m.summary["speed"]["avg_moving_kmh"] == pytest.approx(
        (1.33 + 5 + 5) / 3 * 3.6, abs=0.05)


def test_moving_time_for_running_uses_a_lower_threshold():
    records = make_records(range(5), speed_mps=[0, 0.4, 0.5, 1.0, 1.0], **GPS)
    assert metrics_for(records, sport="running").moving_time_s == 3
    assert metrics_for(records, sport="cycling").moving_time_s == 0


def test_moving_time_is_null_without_speed():
    m = metrics_for(make_records(range(5), hr=100, **GPS))
    assert m.moving_time_s is None
    assert m.summary["speed"] is None


# --- normalized power ----------------------------------------------------

def test_normalized_power_of_a_constant_series_is_that_constant():
    assert normalized_power([200] * 600) == pytest.approx(200)


def test_normalized_power_of_a_known_alternating_series():
    # 30 s at 100 W and 30 s at 300 W, repeated. Every 30 s window that
    # contains k seconds of 300 W has the mean 100 + 200 * k / 30.
    stream = ([100] * 30 + [300] * 30) * 10
    means = []
    for i in range(29, len(stream)):
        means.append(sum(stream[i - 29:i + 1]) / 30)
    expected = (sum(m ** 4 for m in means) / len(means)) ** 0.25
    assert normalized_power(stream) == pytest.approx(expected)
    assert 200 < expected < 300


def test_normalized_power_counts_missing_seconds_as_zero():
    assert normalized_power([200] * 300 + [None] * 300) < 200


def test_normalized_power_is_null_below_five_minutes():
    assert normalized_power([200] * 299) is None
    assert normalized_power([200] * 300) == pytest.approx(200)
    assert normalized_power([None] * 600) is None


def test_normalized_power_in_the_summary():
    m = metrics_for(steady(601))
    assert m.summary["power"]["normalized_w"] == 200
    assert metrics_for(steady(100)).summary["power"]["normalized_w"] is None


# --- best efforts --------------------------------------------------------

def test_best_mean_finds_a_known_peak():
    stream = [100] * 100 + [400] * 60 + [100] * 100
    assert best_mean(stream, 1, True) == 400
    assert best_mean(stream, 60, True) == 400
    assert best_mean(stream, 120, True) == 250
    assert best_mean(stream, 260, True) == pytest.approx(
        (200 * 100 + 60 * 400) / 260)


def test_best_mean_longer_than_the_stream_is_null():
    assert best_mean([100] * 59, 60, True) is None
    assert best_mean([100] * 60, 60, True) == 100


def test_best_power_counts_missing_seconds_as_zero():
    stream = [300] * 19 + [None] + [100] * 20
    assert best_mean(stream, 20, True) == pytest.approx(300 * 19 / 20)


def test_best_hr_averages_the_valid_seconds():
    stream = [150] * 19 + [None] + [100] * 20
    assert best_mean(stream, 20, False) == 150


def test_window_with_too_many_missing_seconds_is_skipped():
    stream = [400] * 17 + [None] * 3 + [100] * 20
    # 3 of 20 missing is above 10 %. Every 20 s window that touches the
    # 400 W block contains all three, so the block cannot win.
    assert best_mean(stream, 20, True) == 100
    # Two missing seconds are tolerated and count as 0 W.
    assert best_mean([400] * 18 + [None] * 2, 20, True) == 360
    assert best_mean([400] * 17 + [None] * 3, 20, True) is None


def test_best_efforts_in_the_metrics():
    records = steady(601, power_w=lambda i: 400 if 100 <= i < 160 else 100,
                     hr=lambda i: 150 if 100 <= i < 160 else 110)
    best = metrics_for(records).best_efforts
    assert best["durations_s"] == BEST_EFFORT_DURATIONS_S
    by_duration = dict(zip(best["durations_s"], best["power_w"]))
    assert by_duration[1] == 400
    assert by_duration[60] == 400
    assert by_duration[120] == 250
    assert by_duration[600] == 130
    assert by_duration[1200] is None
    hr_by_duration = dict(zip(best["durations_s"], best["hr"]))
    assert hr_by_duration[60] == 150
    assert hr_by_duration[3600] is None


def test_best_efforts_metric_is_null_without_values():
    best = metrics_for(make_records(range(100), hr=120, **GPS)).best_efforts
    assert best["power_w"] is None
    assert best["hr"][0] == 120


# --- halves --------------------------------------------------------------

def test_halves_split_the_stream_in_the_middle():
    records = steady(1201, hr=lambda i: 120 if i <= 600 else 140,
                     power_w=lambda i: 200 if i <= 600 else 180)
    m = metrics_for(records)
    assert m.summary["first_half"] == {
        "avg_hr": 120, "avg_w": 200, "normalized_w": 200}
    assert m.summary["second_half"] == {
        "avg_hr": 140, "avg_w": 180, "normalized_w": 180}


def test_halves_without_data():
    m = metrics_for(make_records(range(3), speed_mps=5.0, **GPS))
    assert m.summary["first_half"] == {
        "avg_hr": None, "avg_w": None, "normalized_w": None}


# --- flags ---------------------------------------------------------------

def test_clean_activity_has_no_flags():
    assert metrics_for(steady(601)).flags == []


def test_flags_are_a_subset_of_the_fixed_list_in_its_order():
    records = make_records(range(5), hr=[250, 20, 100, None, None],
                           power_w=[9000, 1, None, None, None])
    m = metrics_for(records, checksum_ok=False, session_count=2)
    assert set(m.flags) <= set(FLAGS)
    assert m.flags == [f for f in FLAGS if f in m.flags]


def flags(records, **overrides):
    return metrics_for(records, **overrides).flags


def test_flag_no_hr():
    assert "no_hr" in flags(steady(20, hr=None))
    assert "no_hr" not in flags(steady(20))


def test_flag_hr_partial():
    assert "hr_partial" in flags(steady(21, hr=[120] * 11 + [None] * 10))
    assert "hr_partial" not in flags(steady(21, hr=[120] * 20 + [None]))
    assert "hr_partial" not in flags(steady(21, hr=None))


def test_flag_hr_wrist():
    assert "hr_wrist" in flags(steady(20), sensors=[], has_wrist_hr=True)
    assert "hr_wrist" not in flags(steady(20), has_wrist_hr=True)
    assert "hr_wrist" not in flags(steady(20), sensors=[], has_wrist_hr=False)
    assert "hr_wrist" not in flags(
        steady(20, hr=None), sensors=[], has_wrist_hr=True)


def test_flag_power_partial():
    assert "power_partial" in flags(
        steady(21, power_w=[200] * 11 + [None] * 10))
    assert "power_partial" not in flags(steady(21, power_w=None))


def test_flag_no_gps():
    some = dict(lat=[10.0] * 2 + [None] * 98, lon=[20.0] * 2 + [None] * 98)
    assert "no_gps" in flags(steady(100, **some))
    assert "no_gps" not in flags(steady(100, **some),
                                 sub_sport="indoor_cycling")
    # No position at all counts as an indoor activity.
    assert "no_gps" not in flags(steady(100, lat=None, lon=None))
    assert "no_gps" not in flags(steady(100))


def test_flag_recording_gaps():
    offsets = list(range(100)) + list(range(300, 400))
    records = make_records(offsets, hr=120, **GPS)
    assert "recording_gaps" in flags(records)
    # A step of 50 s is ordinary sparse recording, not a gap.
    sparse = make_records(list(range(1000)) + list(range(1050, 2000)),
                          hr=120, **GPS)
    assert "recording_gaps" not in flags(sparse)
    # One real gap of 121 s is flagged even in a ten-hour activity.
    assert "recording_gaps" in flags(make_records(
        list(range(1000)) + list(range(1121, 36000)), hr=120, **GPS))


def test_flag_timer_mismatch():
    session = {"total_timer_time": 1000.0, "total_elapsed_time": 1000.0}
    assert "timer_mismatch" in flags(steady(601), session=session)
    close = {"total_timer_time": 620.0, "total_elapsed_time": 620.0}
    assert "timer_mismatch" not in flags(steady(601), session=close)


def test_flag_timer_exceeds_elapsed():
    session = {"total_timer_time": 620.0, "total_elapsed_time": 600.0}
    assert "timer_exceeds_elapsed" in flags(steady(601), session=session)
    equal = {"total_timer_time": 600.5, "total_elapsed_time": 600.0}
    assert "timer_exceeds_elapsed" not in flags(steady(601), session=equal)


def test_flag_checksum_failed():
    assert "checksum_failed" in flags(steady(20), checksum_ok=False)


def test_flag_multiple_sessions():
    assert "multiple_sessions" in flags(steady(20), session_count=2)


def test_flag_device_settings_missing():
    settings = {"hr_zone_bounds": None, "power_zone_bounds": None}
    assert "device_settings_missing" in flags(
        steady(20), device_settings=settings)
    only_hr = {"hr_zone_bounds": [80, 100, 120, 140, 160, 180],
               "power_zone_bounds": None}
    assert "device_settings_missing" not in flags(
        steady(20), device_settings=only_hr)

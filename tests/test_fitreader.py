from datetime import timedelta

import pytest

import fitbuilder as fb
from fitzones.fitreader import (
    FitReadError,
    NotAnActivity,
    decode_right_balance_record,
    decode_right_balance_session,
    read_activity,
)


def test_built_file_reads_back_with_the_same_records():
    activity = read_activity(fb.build_activity())
    assert activity.checksum_ok is True
    assert len(activity.records) == 60
    first, last = activity.records[0], activity.records[-1]
    assert first.t == fb.T0
    assert last.t == fb.T0 + timedelta(seconds=59)
    assert (first.hr, first.power_w, first.cadence_rpm) == (120, 200, 90)
    assert last.hr == 129
    assert first.speed_mps == pytest.approx(6.0)
    assert last.altitude_m == pytest.approx(311.8, abs=0.11)
    assert last.distance_m == pytest.approx(354.0)
    assert first.temperature_c == 12
    assert activity.sport == "cycling"
    assert activity.sub_sport == "gravel_cycling"
    assert activity.profile_name == "Gravel"
    assert activity.start == fb.T0
    assert activity.session_count == 1


def test_positions_are_converted_from_semicircles_to_degrees():
    activity = read_activity(fb.build_activity())
    assert activity.records[0].lat == pytest.approx(10.0, abs=1e-6)
    assert activity.records[0].lon == pytest.approx(20.0, abs=1e-6)
    assert activity.records[10].lat == pytest.approx(10.0001, abs=1e-6)


def test_position_needs_both_coordinates():
    recs = fb.records(range(3), heart_rate=100,
                      position_lat=fb.semicircles(10.0))
    activity = read_activity(fb.build_activity(recs))
    assert activity.records[0].lat is None
    assert activity.records[0].lon is None


def test_plain_speed_and_altitude_are_used_when_enhanced_is_missing():
    recs = fb.records(range(3), speed=4.5, altitude=250.0)
    record = read_activity(fb.build_activity(recs)).records[0]
    assert record.speed_mps == pytest.approx(4.5)
    assert record.altitude_m == pytest.approx(250.0, abs=0.11)


def test_missing_fields_are_none():
    recs = fb.records(range(3), heart_rate=[100, None, 102])
    activity = read_activity(fb.build_activity(recs))
    assert [r.hr for r in activity.records] == [100, None, 102]
    assert activity.records[0].power_w is None
    assert activity.records[0].lat is None


def test_records_are_sorted_and_one_per_second():
    recs = fb.records([2, 0, 1, 1], heart_rate=[102, 100, 101, 111])
    activity = read_activity(fb.build_activity(
        recs, timer_events=[(0, "start"), (2, "stop_all")]))
    assert [r.hr for r in activity.records] == [100, 111, 102]


@pytest.mark.parametrize("offset", [3600, 7200, -18000, 19800, 0])
def test_local_offset(offset):
    activity = read_activity(fb.build_activity(utc_offset_s=offset))
    assert activity.utc_offset_s == offset


def test_local_offset_is_rounded_to_quarter_hours():
    activity = read_activity(fb.build_activity(utc_offset_s=3600 + 7))
    assert activity.utc_offset_s == 3600


def test_local_offset_missing():
    activity = read_activity(fb.build_activity(utc_offset_s=None))
    assert activity.utc_offset_s is None


def test_timer_events():
    data = fb.build_activity(timer_events=[
        (0, "start"), (20, "stop_all"), (30, "start"), (59, "stop")])
    events = read_activity(data).timer_events
    assert [(e.t - fb.T0).total_seconds() for e in events] == [0, 20, 30, 59]
    assert [e.running for e in events] == [True, False, True, False]


def test_no_timer_events():
    assert read_activity(fb.build_activity(timer_events=None)).timer_events == []


def test_sensors_are_listed_once_each():
    data = fb.build_activity(
        sensors=[fb.HR_STRAP, fb.POWER_METER, fb.HR_STRAP, fb.POWER_METER])
    sensors = read_activity(data).sensors
    assert [s.type for s in sensors] == ["bike_power", "heart_rate"]
    power, strap = sensors
    assert power.manufacturer == "garmin"
    assert power.product == "vector_3"
    assert power.serial_number == 77
    assert power.connection == "antplus"
    assert strap.manufacturer == "wahoo_fitness"
    assert strap.product == "1"


def test_wrist_heart_rate_sensor_is_noticed():
    assert read_activity(fb.build_activity(wrist_hr=True)).has_wrist_hr is True
    assert read_activity(fb.build_activity()).has_wrist_hr is False


def test_recorder():
    recorder = read_activity(fb.build_activity()).recorder
    assert recorder == {
        "manufacturer": "garmin", "product": "edge_530",
        "software_version": 1.5, "serial_number": 123456,
    }


def test_right_balance_decoding():
    assert decode_right_balance_record(183) == 55
    assert decode_right_balance_record(55) is None
    assert decode_right_balance_record(None) is None
    assert decode_right_balance_session(38293) == pytest.approx(55.25)
    assert decode_right_balance_session(5525) is None
    assert decode_right_balance_session(None) is None


def test_right_balance_in_records():
    recs = fb.records(range(3), power=200, left_right_balance=[183, 55, None])
    activity = read_activity(fb.build_activity(recs))
    assert [r.balance_right_pct for r in activity.records] == [55, None, None]


def test_device_settings_from_the_file():
    settings = read_activity(fb.build_activity()).device_settings
    assert settings == {
        "weight_kg": 70.0, "resting_hr": 50, "max_hr": 180,
        "threshold_hr": 160, "ftp_w": 200,
        "hr_zone_bounds": [80, 100, 120, 140, 160, 180],
        "power_zone_bounds": [0, 110, 150, 180, 210, 240, 300, 300],
    }


def test_device_settings_without_time_in_zone():
    settings = read_activity(
        fb.build_activity(time_in_zone=None)).device_settings
    assert settings["hr_zone_bounds"] is None
    assert settings["power_zone_bounds"] is None
    assert settings["max_hr"] == 180
    assert settings["ftp_w"] == 200


def test_device_settings_absent():
    settings = read_activity(fb.build_activity(
        time_in_zone=None, zones_target=None, user_profile=None,
    )).device_settings
    assert set(settings.values()) == {None}


def test_zero_resting_and_threshold_heart_rate_become_none():
    settings = read_activity(fb.build_activity(
        user_profile={"weight": 80.0, "resting_heart_rate": 0},
        zones_target={"max_heart_rate": 190, "threshold_heart_rate": 0,
                      "functional_threshold_power": 200},
        time_in_zone=None,
    )).device_settings
    assert settings["resting_hr"] is None
    assert settings["threshold_hr"] is None
    assert settings["max_hr"] == 190


def test_device_summary():
    data = fb.build_activity(session={
        "avg_heart_rate": 130, "max_heart_rate": 170, "avg_power": 180,
        "max_power": 700, "normalized_power": 190, "intensity_factor": 0.95,
        "training_stress_score": 100.5, "total_work": 1500500,
        "avg_cadence": 85, "max_cadence": 110, "total_calories": 1500,
        "avg_temperature": 15, "total_training_effect": 3.5,
        "total_anaerobic_training_effect": 1.5, "left_right_balance": 38293,
    })
    summary = read_activity(data).device_summary
    assert summary["avg_hr"] == 130
    assert summary["max_hr"] == 170
    assert summary["avg_power_w"] == 180
    assert summary["max_power_w"] == 700
    assert summary["normalized_power_w"] == 190
    assert summary["intensity_factor"] == pytest.approx(0.95)
    assert summary["tss"] == pytest.approx(100.5)
    assert summary["work_kj"] == pytest.approx(1500.5)
    assert summary["avg_cadence_rpm"] == 85
    assert summary["max_cadence_rpm"] == 110
    assert summary["calories_kcal"] == 1500
    assert summary["avg_temperature_c"] == 15
    assert summary["aerobic_training_effect"] == pytest.approx(3.5)
    assert summary["anaerobic_training_effect"] == pytest.approx(1.5)
    assert summary["balance_right_pct"] == pytest.approx(55.25)
    assert summary["time_in_hr_zone_s"] == [0, 0, 10, 50, 0, 0, 0]
    assert summary["time_in_power_zone_s"] == [0, 0, 12, 36, 12, 0, 0, 0, 0, 0]


def test_device_summary_without_values():
    summary = read_activity(
        fb.build_activity(time_in_zone=None)).device_summary
    assert set(summary.values()) == {None}


def test_laps():
    laps = [
        {"start_time": fb.T0 + timedelta(seconds=30),
         "total_elapsed_time": 29.0, "total_timer_time": 29.0,
         "total_distance": 174.0, "lap_trigger": "session_end"},
        {"start_time": fb.T0, "total_elapsed_time": 30.0,
         "total_timer_time": 28.0, "total_distance": 180.0,
         "avg_heart_rate": 125, "max_heart_rate": 130, "avg_power": 220,
         "normalized_power": 221, "avg_cadence": 90, "total_ascent": 6,
         "total_descent": 1, "lap_trigger": "manual"},
    ]
    parsed = read_activity(fb.build_activity(laps=laps)).laps
    assert [lap.start for lap in parsed] == [
        fb.T0, fb.T0 + timedelta(seconds=30)]
    first = parsed[0]
    assert first.elapsed_time_s == 30.0
    assert first.timer_time_s == 28.0
    assert first.distance_m == 180.0
    assert (first.avg_hr, first.max_hr) == (125, 130)
    assert (first.avg_power_w, first.normalized_power_w) == (220, 221)
    assert first.avg_cadence_rpm == 90
    assert (first.ascent_m, first.descent_m) == (6, 1)
    assert first.trigger == "manual"
    assert parsed[1].avg_hr is None
    assert parsed[1].trigger == "session_end"


def test_two_sessions_are_counted_and_the_first_is_used():
    activity = read_activity(fb.build_activity(sessions=2))
    assert activity.session_count == 2
    assert activity.sport == "cycling"


def test_file_without_session_is_not_an_activity():
    with pytest.raises(NotAnActivity):
        read_activity(fb.build_activity(session=None))


def test_file_without_records_is_not_an_activity():
    with pytest.raises(NotAnActivity):
        read_activity(fb.build_activity([], timer_events=None))


def test_other_file_type_is_not_an_activity():
    with pytest.raises(NotAnActivity):
        read_activity(fb.build_activity(file_type="workout"))


def test_truncated_file_fails_the_checksum_or_the_read():
    data = fb.build_activity()
    try:
        activity = read_activity(data[: len(data) // 2])
    except FitReadError:
        return
    assert activity.checksum_ok is False


def test_corrupted_byte_fails_the_checksum_or_the_read():
    data = bytearray(fb.build_activity())
    data[-10] ^= 0xFF
    try:
        activity = read_activity(bytes(data))
    except (FitReadError, NotAnActivity):
        return
    assert activity.checksum_ok is False


@pytest.mark.parametrize("data", [b"", b"not a fit file at all", b"\x00" * 64])
def test_bytes_that_are_not_fit_raise(data):
    with pytest.raises(FitReadError):
        read_activity(data)

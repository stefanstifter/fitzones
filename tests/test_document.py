import copy
import json
from datetime import datetime, timedelta, timezone

import jsonschema
import pytest

import fitbuilder as fb
from fitzones import COMPUTE_VERSION, GENERATOR, SCHEMA_VERSION
from fitzones.document import (
    TOP_LEVEL_ORDER,
    activity_id,
    convert_bytes,
    local_text,
)
from fitzones.jsonio import dumps_document, read_json, write_document, write_text_atomic
from fitzones.metrics import FLAGS
from fitzones.schema import _structural_errors, load_schema, validation_errors

NOW = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc)


def convert(data=None, name="2026-01-01_1100_gravel_cycling.fit"):
    return convert_bytes(data or fb.build_activity(), name, generated_at=NOW)


@pytest.fixture(scope="module")
def document():
    return convert(fb.build_activity(
        sensors=[fb.HR_STRAP, fb.POWER_METER],
        laps=[{"start_time": fb.T0, "total_elapsed_time": 59.0,
               "total_timer_time": 59.0, "total_distance": 354.0,
               "avg_heart_rate": 125, "lap_trigger": "session_end"}],
        timer_events=[(0, "start"), (20, "stop_all"), (30, "start"),
                      (59, "stop_all")],
    ))


def test_schema_file_is_a_valid_schema():
    jsonschema.Draft202012Validator.check_schema(load_schema())
    assert load_schema()["$id"].endswith("activity-1.schema.json")
    assert load_schema()["properties"]["schema_version"] == {"const": SCHEMA_VERSION}


def test_document_of_a_built_file_validates(document):
    assert validation_errors(document) == []


def test_top_level_order(document):
    assert list(document) == TOP_LEVEL_ORDER
    assert load_schema()["required"] == TOP_LEVEL_ORDER


def test_id_and_source(document):
    assert document["id"] == "2026-01-01_1100_gravel_cycling"
    source = document["source"]
    assert source["file"] == "2026-01-01_1100_gravel_cycling.fit"
    assert len(source["sha256"]) == 64
    assert source["size_bytes"] > 0
    assert source["checksum_ok"] is True
    assert source["generated_at"] == "2026-01-02T12:00:00Z"
    assert source["generator"] == GENERATOR
    assert source["sdk"].startswith("garmin-fit-sdk ")
    assert source["compute_version"] == COMPUTE_VERSION


@pytest.mark.parametrize("name, expected", [
    ("2026-01-01_1100_gravel_cycling.fit", "2026-01-01_1100_gravel_cycling"),
    ("RIDE.FIT", "RIDE"),
    ("my ride (1).fit", "my_ride__1_"),
    ("export.zip/sub/äö ride.fit", "___ride"),
    ("a.b.fit", "a.b"),
])
def test_activity_id(name, expected):
    assert activity_id(name) == expected


def test_activity_block(document):
    activity = document["activity"]
    assert activity["sport"] == "cycling"
    assert activity["sub_sport"] == "gravel_cycling"
    assert activity["profile_name"] == "Gravel"
    assert activity["indoor"] is False
    assert activity["start_time_utc"] == "2026-01-01T10:00:00Z"
    assert activity["start_time_local"] == "2026-01-01T11:00:00+01:00"
    assert activity["utc_offset_s"] == 3600
    assert activity["elapsed_time_s"] == 59
    assert activity["timer_time_s"] == 59
    assert activity["distance_m"] == 354
    assert activity["ascent_m"] == 12
    assert activity["descent_m"] == 3
    assert activity["start_position"] == [10.0, 20.0]


def test_local_time_text():
    t = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)
    assert local_text(t, 3600) == "2027-01-01T00:30:00+01:00"
    assert local_text(t, -18000) == "2026-12-31T18:30:00-05:00"
    assert local_text(t, 19800) == "2027-01-01T05:00:00+05:30"
    assert local_text(t, 0) == "2026-12-31T23:30:00+00:00"
    assert local_text(t, None) is None


def test_without_offset_local_time_is_null():
    doc = convert(fb.build_activity(utc_offset_s=None))
    assert doc["activity"]["start_time_local"] is None
    assert doc["activity"]["utc_offset_s"] is None
    assert validation_errors(doc) == []


def test_devices(document):
    devices = document["devices"]
    assert devices["recorder"]["product"] == "edge_530"
    assert devices["heart_rate"] == {
        "source": "strap", "manufacturer": "wahoo_fitness", "product": "1"}
    assert devices["power"] == {
        "manufacturer": "garmin", "product": "vector_3",
        "serial_number": 77, "dual_sided": False}
    assert [s["type"] for s in devices["sensors"]] == [
        "bike_power", "heart_rate"]


def test_heart_rate_source_wrist_and_unknown():
    wrist = convert(fb.build_activity(wrist_hr=True))
    assert wrist["devices"]["heart_rate"]["source"] == "wrist"
    assert wrist["devices"]["heart_rate"]["product"] == "edge_530"
    assert "hr_wrist" in wrist["flags"]
    unknown = convert(fb.build_activity())
    assert unknown["devices"]["heart_rate"] == {
        "source": "unknown", "manufacturer": None, "product": None}


def test_dual_sided_power():
    recs = fb.records(range(10), power=200, left_right_balance=183)
    doc = convert(fb.build_activity(recs, sensors=[fb.POWER_METER]))
    assert doc["devices"]["power"]["dual_sided"] is True
    assert doc["series"]["balance_right_pct"][0] == 55
    assert doc["summary"]["power"]["balance_right_pct"] == 55.0


def test_pauses_and_laps(document):
    assert document["pauses"] == [{"start_s": 20, "end_s": 30}]
    assert document["summary"]["coverage"]["timed_s"] == 49
    assert document["laps"] == [{
        "start_s": 0, "elapsed_time_s": 59, "timer_time_s": 59,
        "distance_m": 354, "avg_hr": 125, "max_hr": None,
        "avg_power_w": None, "normalized_power_w": None,
        "avg_cadence_rpm": None, "ascent_m": None, "descent_m": None,
        "trigger": "session_end"}]


def test_series_columns(document):
    series = document["series"]
    assert series["fields"] == [
        "t_s", "hr", "power_w", "cadence_rpm", "speed_mps", "altitude_m",
        "distance_m", "lat", "lon", "temperature_c"]
    assert set(series) == set(series["fields"]) | {"fields"}
    lengths = {len(series[name]) for name in series["fields"]}
    assert lengths == {60}
    assert series["t_s"][:3] == [0, 1, 2]


def test_empty_columns_are_left_out_of_series():
    recs = fb.records(range(5), heart_rate=[100, None, 102, 103, 104])
    doc = convert(fb.build_activity(recs))
    assert doc["series"]["fields"] == ["t_s", "hr"]
    assert doc["series"]["hr"] == [100, None, 102, 103, 104]
    assert validation_errors(doc) == []


def test_rounding_in_series():
    recs = fb.records(
        range(2), enhanced_speed=5.4321, enhanced_altitude=500.2,
        distance=[0.0, 5.43], position_lat=fb.semicircles(10.1234567),
        position_long=fb.semicircles(20.7654321),
        enhanced_respiration_rate=30.5)
    series = convert(fb.build_activity(recs))["series"]
    assert series["speed_mps"][0] == 5.432
    assert series["altitude_m"][0] == 500.2
    assert series["distance_m"] == [0, 5.43]
    assert series["lat"][0] == 10.123457
    assert series["lon"][0] == 20.765432
    assert series["respiration_rate"][0] == 30.5


def test_missing_is_null_never_zero():
    recs = fb.records(range(5), enhanced_speed=5.0)
    doc = convert(fb.build_activity(
        recs, time_in_zone=None, zones_target=None, user_profile=None,
        session={"total_distance": None, "total_ascent": None,
                 "total_descent": None}))
    assert doc["summary"]["hr"] is None
    assert doc["summary"]["power"] is None
    assert doc["histograms"]["hr"] is None
    assert doc["best_efforts"]["power_w"] is None
    assert doc["devices"]["heart_rate"] is None
    assert doc["devices"]["power"] is None
    assert doc["activity"]["distance_m"] is None
    assert doc["activity"]["ascent_m"] is None
    assert set(doc["device_settings"].values()) == {None}
    assert set(doc["device_summary"].values()) == {None}
    assert doc["activity"]["start_position"] is None
    assert validation_errors(doc) == []


@pytest.mark.parametrize("columns, sub_sport", [
    (dict(power=200, enhanced_speed=6.0,
          position_lat=fb.semicircles(10.0), position_long=fb.semicircles(20.0)),
     "road"),
    (dict(heart_rate=120, enhanced_speed=6.0,
          position_lat=fb.semicircles(10.0), position_long=fb.semicircles(20.0)),
     "mountain"),
    (dict(heart_rate=120, power=200, cadence=90), "indoor_cycling"),
])
def test_activities_without_hr_power_or_gps_validate(columns, sub_sport):
    doc = convert(fb.build_activity(
        fb.records(range(30), **columns), sub_sport=sub_sport))
    assert validation_errors(doc) == []


def test_indoor():
    indoor = convert(fb.build_activity(
        fb.records(range(30), heart_rate=120), sub_sport="indoor_cycling"))
    assert indoor["activity"]["indoor"] is True
    assert "no_gps" not in indoor["flags"]


def test_every_flag_is_accepted_and_an_unknown_one_rejected(document):
    doc = copy.deepcopy(document)
    doc["flags"] = list(FLAGS)
    assert validation_errors(doc) == []
    doc["flags"] = ["made_up"]
    assert validation_errors(doc) != []


def test_an_extra_member_is_rejected(document):
    doc = copy.deepcopy(document)
    doc["extra"] = 1
    assert validation_errors(doc) != []
    doc = copy.deepcopy(document)
    doc["activity"]["extra"] = 1
    assert validation_errors(doc) != []


def test_a_missing_member_is_rejected(document):
    doc = copy.deepcopy(document)
    del doc["histograms"]
    assert validation_errors(doc) != []


def test_wrong_schema_version_is_rejected(document):
    doc = copy.deepcopy(document)
    doc["schema_version"] = 2
    assert validation_errors(doc) != []


def test_structural_check_without_jsonschema(document):
    assert _structural_errors(document) == []
    doc = copy.deepcopy(document)
    del doc["series"]
    doc["extra"] = 1
    doc["flags"] = "x"
    errors = _structural_errors(doc)
    assert any("series" in e for e in errors)
    assert any("extra" in e for e in errors)
    assert any("flags" in e for e in errors)
    assert _structural_errors([]) != []


# --- the file on disk ----------------------------------------------------

def test_one_top_level_member_per_line(document):
    text = dumps_document(document)
    lines = text.splitlines()
    assert lines[0] == "{" and lines[-1] == "}"
    assert len(lines) == len(TOP_LEVEL_ORDER) + 2
    assert lines[1] == '"schema_version":1,'
    assert lines[-2].startswith('"series":')
    assert text.endswith("}\n")
    assert json.loads(text) == document


def test_output_is_byte_identical_for_the_same_input():
    data = fb.build_activity()
    assert dumps_document(convert(data)) == dumps_document(convert(data))


def test_only_generated_at_differs_between_runs():
    data = fb.build_activity()
    first = convert_bytes(data, "a.fit", generated_at=NOW)
    second = convert_bytes(data, "a.fit",
                           generated_at=NOW + timedelta(hours=1))
    assert first["source"].pop("generated_at") != second["source"].pop(
        "generated_at")
    assert first == second


def test_write_and_read(tmp_path, document):
    path = tmp_path / "activities" / "2026" / "a.json"
    write_document(path, document)
    assert read_json(path) == document
    assert [p.name for p in path.parent.iterdir()] == ["a.json"]


def test_non_finite_numbers_are_refused(document):
    doc = copy.deepcopy(document)
    doc["activity"]["distance_m"] = float("nan")
    with pytest.raises(ValueError):
        dumps_document(doc)


def test_failed_write_leaves_the_old_file_intact(tmp_path, monkeypatch):
    path = tmp_path / "a.json"
    write_text_atomic(path, "old\n")

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(OSError):
        write_text_atomic(path, "new\n")
    assert path.read_text() == "old\n"
    assert [p.name for p in tmp_path.iterdir()] == ["a.json"]


def test_written_files_get_ordinary_permissions(tmp_path):
    import os

    path = tmp_path / "a.json"
    old = os.umask(0o022)
    try:
        write_text_atomic(path, "x\n")
    finally:
        os.umask(old)
    assert path.stat().st_mode & 0o777 == 0o644

import json
from datetime import datetime, timezone

import pytest

import fitbuilder as fb
from fitzones.cli import main
from fitzones.report import duration_text, zone_lines
from fitzones.sync import sync


def ride(year, month, day, hour=8, offset=3600, **kwargs):
    start = datetime(year, month, day, hour, 0, 0, tzinfo=timezone.utc)
    recs = kwargs.pop("record_messages", None) or fb.default_records(start=start)
    return fb.build_activity(recs, start=start, utc_offset_s=offset, **kwargs)


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FITZONES_SOURCE", raising=False)
    monkeypatch.delenv("FITZONES_OUT", raising=False)
    source = tmp_path / "fit"
    source.mkdir()
    (source / "2026-01-10_0900_gravel_cycling.fit").write_bytes(ride(2026, 1, 10))
    (source / "2026-02-10_0900_road_biking.fit").write_bytes(
        ride(2026, 2, 10, sub_sport="road"))
    start = datetime(2026, 3, 15, 8, tzinfo=timezone.utc)
    (source / "2026-03-15_0900_running.fit").write_bytes(ride(
        2026, 3, 15, sport="running", sub_sport="generic", profile_name="Run",
        wrist_hr=True,
        record_messages=fb.records(range(60), start=start, heart_rate=140,
                                   enhanced_speed=3.0)))
    # 23:30 UTC on the 31st is already January 1st at UTC+1.
    (source / "2027-01-01_0030_mountain_biking.fit").write_bytes(
        ride(2026, 12, 31, hour=23, sub_sport="mountain"))
    data = tmp_path / "data"
    sync(source, data)
    return data


def run(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def ids(capsys, *argv):
    code, out, _ = run(capsys, "list", "--json", *argv)
    assert code == 0
    return [e["id"] for e in json.loads(out)]


ALL = ["2026-01-10_0900_gravel_cycling", "2026-02-10_0900_road_biking", "2026-03-15_0900_running",
       "2027-01-01_0030_mountain_biking"]


def test_duration_text():
    assert duration_text(0) == "0:00:00"
    assert duration_text(3725.4) == "1:02:05"
    assert duration_text(36000) == "10:00:00"
    assert duration_text(None) == "-"


# --- list ----------------------------------------------------------------

def test_list_all(out, capsys):
    assert ids(capsys) == ALL


def test_list_json_equals_the_index_entries(out, capsys):
    _, text, _ = run(capsys, "list", "--json")
    index = json.loads((out / "index.json").read_text())
    assert json.loads(text) == index["activities"]


def test_list_filters(out, capsys):
    assert ids(capsys, "--sport", "running") == ["2026-03-15_0900_running"]
    assert ids(capsys, "--sport", "cycling") == [
        "2026-01-10_0900_gravel_cycling", "2026-02-10_0900_road_biking", "2027-01-01_0030_mountain_biking"]
    assert ids(capsys, "--sub-sport", "road") == ["2026-02-10_0900_road_biking"]
    assert ids(capsys, "--has-power") == [
        "2026-01-10_0900_gravel_cycling", "2026-02-10_0900_road_biking", "2027-01-01_0030_mountain_biking"]
    assert ids(capsys, "--has-hr") == ALL
    assert ids(capsys, "--limit", "2") == ALL[-2:]


def test_list_filters_combined(out, capsys):
    assert ids(capsys, "--sport", "cycling", "--since", "2026-02-01",
               "--until", "2026-12-31") == ["2026-02-10_0900_road_biking"]
    assert ids(capsys, "--sport", "running", "--has-power") == []


def test_list_date_limits_use_local_dates(out, capsys):
    assert ids(capsys, "--since", "2026-02-10", "--until", "2026-03-15") == [
        "2026-02-10_0900_road_biking", "2026-03-15_0900_running"]
    # Locally the last ride starts on 2027-01-01.
    assert ids(capsys, "--until", "2026-12-31") == ALL[:3]
    assert ids(capsys, "--since", "2027-01-01") == ["2027-01-01_0030_mountain_biking"]


def test_list_text(out, capsys):
    code, text, _ = run(capsys, "list")
    lines = text.splitlines()
    assert code == 0
    assert lines[0].split() == ["date", "time", "sport", "duration", "km",
                                "hr", "W", "id", "flags"]
    assert len(lines) == 5
    assert "2026-01-10" in lines[1] and "gravel_cycling" in lines[1]
    assert "running" in lines[3] and "hr_wrist" in lines[3]
    assert lines[4].startswith("2027-01-01  00:00")


def test_list_without_matches(out, capsys):
    code, text, _ = run(capsys, "list", "--sport", "swimming")
    assert code == 0 and text.strip() == "no activities"


def test_list_empty_store(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    code, text, _ = run(capsys, "list", "--json")
    assert code == 0 and json.loads(text) == []


@pytest.mark.parametrize("argv", [
    ["--since", "10.02.2026"], ["--until", "2026-2-1"], ["--limit", "0"]])
def test_list_bad_arguments_exit_2(out, capsys, argv):
    code, _, err = run(capsys, "list", *argv)
    assert code == 2 and err


# --- show ----------------------------------------------------------------

def test_show_by_id(out, capsys):
    code, text, _ = run(capsys, "show", "2026-01-10_0900_gravel_cycling")
    assert code == 0
    assert text.splitlines()[0] == "2026-01-10_0900_gravel_cycling"
    assert "cycling (gravel_cycling)" in text
    assert "heart rate avg" in text
    assert "normalized" in text
    assert "time in heart rate zones (device)" in text
    assert "120-139 bpm" in text
    assert "time in power zones (device, FTP 200 W)" in text
    assert "best efforts" in text
    assert "flags      none" in text


def test_show_by_unique_prefix(out, capsys):
    code, text, _ = run(capsys, "show", "2026-03")
    assert code == 0 and text.startswith("2026-03-15_0900_running")
    assert "flags      hr_wrist" in text


def test_show_ambiguous_prefix_exits_2(out, capsys):
    code, out_text, err = run(capsys, "show", "2026-")
    assert code == 2 and out_text == ""
    assert "matches several" in err


def test_show_unknown_id_exits_2(out, capsys):
    code, _, err = run(capsys, "show", "1999")
    assert code == 2 and "no activity" in err


def test_show_json_without_and_with_series(out, capsys):
    _, text, _ = run(capsys, "show", "2026-01-10_0900_gravel_cycling", "--json")
    document = json.loads(text)
    assert "series" not in document
    assert document["id"] == "2026-01-10_0900_gravel_cycling"
    _, text, _ = run(capsys, "show", "2026-01-10_0900_gravel_cycling", "--json", "--series")
    full = json.loads(text)
    assert full["series"]["fields"][0] == "t_s"
    stored = json.loads(
        (out / "activities/2026/2026-01-10_0900_gravel_cycling.json").read_text())
    assert full == stored


def test_zone_lines_labels():
    lines = zone_lines([10, 20, 600, 3725, 1800, 1200, 0],
                       [80, 100, 120, 140, 160, 180], "bpm")
    assert [line.strip().rsplit(None, 1)[0].strip() for line in lines] == [
        "below 80 bpm", "80-99 bpm", "100-119 bpm", "120-139 bpm",
        "140-159 bpm", "160-179 bpm", "180 and above bpm"]
    assert lines[3].endswith("1:02:05")
    assert zone_lines(None, None, "W") == []
    power = zone_lines([0, 600, 3600, 1800, 700, 500, 300, 0, 60, 0],
                       [0, 110, 150, 180, 210, 240, 300, 300], "W")
    assert len(power) == 9
    assert power[1].strip().startswith("0-109 W")


# --- doctor --------------------------------------------------------------

def test_doctor_clean_run(out, capsys):
    code, text, _ = run(capsys, "doctor")
    assert code == 0
    assert "checked 4 activity files (jsonschema validation)" in text
    assert "hr_wrist" in text
    assert text.strip().endswith("everything is consistent")


def test_doctor_json(out, capsys):
    code, text, _ = run(capsys, "doctor", "--json")
    report = json.loads(text)
    assert code == 0 and report["ok"] is True
    assert report["checked"] == 4
    assert report["flags"] == {"hr_wrist": 1}
    assert report["orphans"] is None


def test_doctor_names_an_invalid_file(out, capsys):
    path = out / "activities/2026/2026-02-10_0900_road_biking.json"
    document = json.loads(path.read_text())
    document["flags"] = ["made_up"]
    path.write_text(json.dumps(document))
    code, text, _ = run(capsys, "doctor")
    assert code == 1
    assert "invalid   activities/2026/2026-02-10_0900_road_biking.json" in text
    assert "problems found" in text


def test_doctor_names_a_file_that_is_not_json(out, capsys):
    (out / "activities/2026/2026-02-10_0900_road_biking.json").write_text("{ nope")
    code, text, _ = run(capsys, "doctor")
    assert code == 1 and "cannot be read as JSON" in text


def test_doctor_names_a_missing_file(out, capsys):
    (out / "activities/2026/2026-02-10_0900_road_biking.json").unlink()
    code, text, _ = run(capsys, "doctor")
    assert code == 1
    assert "missing   2026-02-10_0900_road_biking" in text


def test_doctor_names_a_file_without_entry(out, capsys):
    source = out / "activities/2026/2026-02-10_0900_road_biking.json"
    document = json.loads(source.read_text())
    document["id"] = "stray"
    (out / "activities/2026/stray.json").write_text(json.dumps(document))
    code, text, _ = run(capsys, "doctor")
    assert code == 1
    assert "unindexed activities/2026/stray.json" in text


def test_doctor_notices_index_and_file_disagreeing(out, capsys):
    path = out / "activities/2026/2026-02-10_0900_road_biking.json"
    document = json.loads(path.read_text())
    document["source"]["sha256"] = "0" * 64
    path.write_text(json.dumps(document))
    code, text, _ = run(capsys, "doctor")
    assert code == 1 and "mismatch  2026-02-10_0900_road_biking" in text


def test_doctor_without_index(out, capsys):
    (out / "index.json").unlink()
    code, text, _ = run(capsys, "doctor")
    assert code == 1 and "index.json is missing" in text


def test_doctor_rebuild_index_restores_a_deleted_index(out, capsys, tmp_path):
    index_path = out / "index.json"
    original = json.loads(index_path.read_text())["activities"]
    index_path.unlink()
    code, text, _ = run(capsys, "doctor", "--rebuild-index")
    assert code == 0 and "rebuilt" in text
    rebuilt = json.loads(index_path.read_text())["activities"]
    # The source file's time is not stored in the activity file; everything
    # else comes back identically.
    for entry in original:
        entry["source"]["mtime_ns"] = 0
    assert rebuilt == original
    # The next sync fills the times in again without converting anything.
    result = sync(tmp_path / "fit", out)
    assert result.unchanged == 4 and result.written == []
    assert all(e["source"]["mtime_ns"] > 0 for e in
               json.loads(index_path.read_text())["activities"])


def test_doctor_lists_orphans_when_a_source_is_given(out, capsys, tmp_path):
    (tmp_path / "fit" / "2026-02-10_0900_road_biking.fit").unlink()
    code, text, _ = run(capsys, "doctor", "--source", str(tmp_path / "fit"))
    assert code == 0
    assert "orphan    2026-02-10_0900_road_biking" in text
    _, text, _ = run(capsys, "doctor", "--json", "--source",
                     str(tmp_path / "fit"))
    assert json.loads(text)["orphans"] == ["2026-02-10_0900_road_biking"]

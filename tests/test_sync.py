import hashlib
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

import fitbuilder as fb
import fitzones
import fitzones.sync as sync_module
from fitzones.cli import main
from fitzones.schema import validation_errors
from fitzones.store import Store
from fitzones.sync import scan_source, sync


def ride(day=15, month=11, year=2026, hour=8, **kwargs):
    """A distinct activity per start time."""
    start = datetime(year, month, day, hour, 0, 0, tzinfo=timezone.utc)
    kwargs.setdefault("record_messages", fb.default_records(start=start))
    return fb.build_activity(kwargs.pop("record_messages"), start=start,
                             **kwargs)


def ride_id(day, hour=9):
    return f"2026-11-{day:02}_{hour:02}00_gravel_cycling"


A, B, C, D = (ride_id(day) for day in (1, 2, 3, 4))
Z1, Z2 = ride_id(10), ride_id(11)


@pytest.fixture
def dirs(tmp_path):
    source = tmp_path / "fit"
    source.mkdir()
    (source / "a.fit").write_bytes(ride(day=1))
    (source / "b.fit").write_bytes(ride(day=2))
    (source / "c.FIT").write_bytes(ride(day=3))
    return source, tmp_path / "data"


def snapshot(folder):
    """Names, sizes, times and hashes of everything below a folder."""
    out = {}
    for root, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(root, name)
            stat = os.stat(path)
            with open(path, "rb") as file:
                digest = hashlib.sha256(file.read()).hexdigest()
            out[os.path.relpath(path, folder)] = (
                stat.st_size, stat.st_mtime_ns, digest)
    return out


def index_of(out):
    return json.loads((out / "index.json").read_text())


def test_first_run_adds_everything(dirs):
    source, out = dirs
    result = sync(source, out)
    assert result.added == [A, B, C]
    assert result.updated == [] and result.failed == []
    assert result.unchanged == 0
    assert result.written == [
        f"activities/2026/{A}.json", f"activities/2026/{B}.json",
        f"activities/2026/{C}.json"]
    for rel in result.written:
        document = json.loads((out / rel).read_text())
        assert validation_errors(document) == []
    index = index_of(out)
    assert index["index_version"] == 1
    assert [e["id"] for e in index["activities"]] == [A, B, C]
    entry = index["activities"][0]
    assert entry["path"] == f"activities/2026/{A}.json"
    assert entry["source"]["rel_path"] == "a.fit"
    assert entry["source"]["size_bytes"] == (source / "a.fit").stat().st_size
    assert entry["source"]["mtime_ns"] == (source / "a.fit").stat().st_mtime_ns
    assert entry["has_hr"] is True and entry["has_power"] is True
    assert entry["sport"] == "cycling"
    assert entry["schema_version"] == fitzones.SCHEMA_VERSION
    assert entry["compute_version"] == fitzones.COMPUTE_VERSION


def test_second_run_reads_nothing(dirs, monkeypatch):
    source, out = dirs
    sync(source, out)
    before = snapshot(out)

    def no_read(*args, **kwargs):
        raise AssertionError("a source file was read")

    monkeypatch.setattr(sync_module, "read_source", no_read)
    result = sync(source, out)
    assert result.unchanged == 3
    assert result.added == result.updated == result.written == []
    assert snapshot(out) == before


def test_source_folder_is_untouched(dirs):
    source, out = dirs
    with zipfile.ZipFile(source / "pack.zip", "w") as archive:
        archive.writestr("z.fit", ride(day=9))
    (source / "broken.fit").write_bytes(b"nope")
    before = snapshot(source)
    sync(source, out)
    sync(source, out, force=True)
    sync(source, out, jobs=2, force=True)
    assert snapshot(source) == before


def test_changed_content_of_the_same_ride_is_updated(dirs):
    source, out = dirs
    sync(source, out)
    (source / "b.fit").write_bytes(ride(day=2, sub_sport="road"))
    result = sync(source, out)
    assert result.updated == [B]  # the id stays, whatever the type is now
    assert result.added == result.orphans == []
    assert result.unchanged == 2
    document = json.loads((out / f"activities/2026/{B}.json").read_text())
    assert document["activity"]["sub_sport"] == "road"


def test_another_ride_in_the_same_file_is_added_and_the_old_one_kept(dirs):
    source, out = dirs
    sync(source, out)
    (source / "b.fit").write_bytes(ride(day=2, hour=10))
    result = sync(source, out)
    assert result.added == [ride_id(2, 11)]
    assert result.updated == []
    assert result.orphans == [B]
    assert (out / f"activities/2026/{B}.json").is_file()
    again = sync(source, out)
    assert (again.unchanged, again.orphans) == (3, [B])


def test_changed_file_named_like_an_id_is_updated(tmp_path):
    source, out = tmp_path / "fit", tmp_path / "data"
    source.mkdir()
    (source / f"{A}.fit").write_bytes(ride(day=1))
    sync(source, out)
    (source / f"{A}.fit").write_bytes(ride(day=1, hour=10))
    assert sync(source, out).updated == [A]


def test_touched_file_with_the_same_content_stays_unchanged(dirs):
    source, out = dirs
    sync(source, out)
    written = (out / f"activities/2026/{A}.json").stat().st_mtime_ns
    os.utime(source / "a.fit", ns=(1, 1))
    result = sync(source, out)
    assert result.unchanged == 3 and result.updated == []
    assert (out / f"activities/2026/{A}.json").stat().st_mtime_ns == written
    # The new time is remembered, so the next run does not hash again.
    entry = index_of(out)["activities"][0]
    assert entry["source"]["mtime_ns"] == 1


def test_new_file_among_old_ones(dirs):
    source, out = dirs
    sync(source, out)
    (source / "sub").mkdir()
    (source / "sub" / "d.fit").write_bytes(ride(day=4))
    result = sync(source, out)
    assert result.added == [D]
    assert result.unchanged == 3
    entry = [e for e in index_of(out)["activities"] if e["id"] == D][0]
    assert entry["source"]["rel_path"] == "sub/d.fit"


def test_broken_file_fails_while_the_rest_succeeds(dirs):
    source, out = dirs
    (source / "broken.fit").write_bytes(b"not a fit file")
    result = sync(source, out)
    assert result.added == [A, B, C]
    assert [f["file"] for f in result.failed] == ["broken.fit"]
    assert result.failed[0]["error"]
    assert not (out / "activities/2026/broken.json").exists()


def test_broken_update_keeps_the_old_activity_file(dirs):
    source, out = dirs
    sync(source, out)
    before = (out / f"activities/2026/{A}.json").read_bytes()
    (source / "a.fit").write_bytes(b"now broken")
    result = sync(source, out)
    assert [f["file"] for f in result.failed] == ["a.fit"]
    assert (out / f"activities/2026/{A}.json").read_bytes() == before
    assert A in [e["id"] for e in index_of(out)["activities"]]


def test_non_activity_file_is_skipped(dirs):
    source, out = dirs
    (source / "workout.fit").write_bytes(fb.build_activity(session=None))
    result = sync(source, out)
    assert result.skipped == [
        {"file": "workout.fit", "reason": "not_activity"}]
    assert result.failed == []


def test_duplicate_content_under_another_name_is_skipped(dirs):
    source, out = dirs
    (source / "copy-of-a.fit").write_bytes((source / "a.fit").read_bytes())
    result = sync(source, out)
    assert result.added == [A, B, C]
    assert result.skipped == [{"file": "copy-of-a.fit", "reason": "duplicate",
                               "duplicate_of": A}]
    assert not (out / "activities/2026/copy-of-a.json").exists()


def test_same_id_with_other_content_gets_a_number(dirs):
    source, out = dirs
    (source / "sub").mkdir()
    (source / "sub" / "a.fit").write_bytes(ride(day=1, sport="cycling",
                                                   profile_name="Other"))
    result = sync(source, out)
    assert result.added == [A, B, C, f"{A}_2"]
    assert result.failed == []
    document = json.loads((out / f"activities/2026/{A}.json").read_text())
    assert document["source"]["file"] == "a.fit"
    document = json.loads((out / f"activities/2026/{A}_2.json").read_text())
    assert document["id"] == f"{A}_2"
    assert document["source"]["file"] == "sub/a.fit"
    assert validation_errors(document) == []


def test_removed_source_is_reported_as_orphan_and_kept(dirs):
    source, out = dirs
    sync(source, out)
    (source / "b.fit").unlink()
    result = sync(source, out)
    assert result.orphans == [B]
    assert (out / f"activities/2026/{B}.json").is_file()
    assert B in [e["id"] for e in index_of(out)["activities"]]
    assert sync(source, out).orphans == [B]


def test_force_converts_everything_again(dirs):
    source, out = dirs
    sync(source, out)
    result = sync(source, out, force=True)
    assert result.updated == [A, B, C]
    assert result.unchanged == 0


def test_dry_run_writes_nothing(dirs):
    source, out = dirs
    result = sync(source, out, dry_run=True)
    assert result.added == [A, B, C]
    assert not out.exists()
    sync(source, out)
    before = snapshot(out)
    (source / "d.fit").write_bytes(ride(day=4))
    (source / "a.fit").write_bytes(ride(day=1, profile_name="Other"))
    result = sync(source, out, dry_run=True)
    assert result.added == [D] and result.updated == [A]
    assert snapshot(out) == before


def test_old_compute_version_is_converted_again(dirs, monkeypatch):
    source, out = dirs
    sync(source, out)
    monkeypatch.setattr(sync_module, "COMPUTE_VERSION",
                        fitzones.COMPUTE_VERSION + 1)
    result = sync(source, out)
    assert result.updated == [A, B, C]


def test_old_schema_version_is_converted_again(dirs, monkeypatch):
    source, out = dirs
    sync(source, out)
    monkeypatch.setattr(sync_module, "SCHEMA_VERSION",
                        fitzones.SCHEMA_VERSION + 1)
    assert sync(source, out).updated == [A, B, C]


def test_missing_activity_file_is_converted_again(dirs):
    source, out = dirs
    sync(source, out)
    (out / f"activities/2026/{B}.json").unlink()
    result = sync(source, out)
    assert result.updated == [B]
    assert (out / f"activities/2026/{B}.json").is_file()


def test_missing_index_is_rebuilt_from_the_activity_files(dirs):
    source, out = dirs
    sync(source, out)
    original = index_of(out)["activities"]
    (out / "index.json").unlink()
    result = sync(source, out)
    assert result.added == [] and result.updated == []
    assert result.unchanged == 3
    assert index_of(out)["activities"] == original


def test_unreadable_index_is_rebuilt(dirs):
    source, out = dirs
    sync(source, out)
    (out / "index.json").write_text("{ not json")
    result = sync(source, out)
    assert result.unchanged == 3
    assert len(index_of(out)["activities"]) == 3


def test_zip_archive_members_are_converted(dirs):
    source, out = dirs
    archive_path = source / "export.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("z1.fit", ride(day=10))
        archive.writestr("inner/z2.FIT", ride(day=11))
        archive.writestr("readme.txt", "hello")
    before = (archive_path.read_bytes(), archive_path.stat().st_mtime_ns)
    result = sync(source, out)
    assert result.added == [A, B, C, Z2, Z1]
    assert (archive_path.read_bytes(), archive_path.stat().st_mtime_ns) == before
    assert sorted(p.name for p in source.iterdir()) == [
        "a.fit", "b.fit", "c.FIT", "export.zip"]
    document = json.loads((out / f"activities/2026/{Z2}.json").read_text())
    assert document["source"]["file"] == "export.zip/inner/z2.FIT"
    assert sync(source, out).unchanged == 5


def test_broken_archive_is_reported(dirs):
    source, out = dirs
    (source / "bad.zip").write_bytes(b"not a zip")
    result = sync(source, out)
    assert [f["file"] for f in result.failed] == ["bad.zip"]
    assert result.added == [A, B, C]


def test_symbolic_links_are_not_followed(dirs, tmp_path):
    source, out = dirs
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.fit").write_bytes(ride(day=15))
    (source / "linked-dir").symlink_to(outside)
    (source / "linked.fit").symlink_to(outside / "x.fit")
    files, _, _ = scan_source(source)
    assert [f.rel_path for f in files] == ["a.fit", "b.fit", "c.FIT"]


def test_year_folder_follows_local_time_around_new_year(tmp_path):
    source = tmp_path / "fit"
    source.mkdir()
    start = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)
    (source / "nye.fit").write_bytes(fb.build_activity(
        fb.default_records(start=start), start=start, utc_offset_s=3600))
    (source / "nye-utc.fit").write_bytes(fb.build_activity(
        fb.default_records(start=start + timedelta(minutes=5)),
        start=start + timedelta(minutes=5), utc_offset_s=None))
    result = sync(source, tmp_path / "data")
    assert sorted(result.written) == [
        "activities/2026/2026-12-31_2335_gravel_cycling.json",
        "activities/2027/2027-01-01_0030_gravel_cycling.json"]


def test_parallel_run_gives_the_same_result(dirs, tmp_path):
    source, out = dirs
    sync(source, out)
    other = tmp_path / "data-parallel"
    result = sync(source, other, jobs=2)
    assert result.added == [A, B, C]

    def stripped(folder):
        docs = {}
        for path in Store(folder).activity_files():
            document = json.loads(path.read_text())
            document["source"].pop("generated_at")
            docs[path.name] = document
        return docs

    assert stripped(out) == stripped(other)


def test_index_is_sorted_by_start_time(tmp_path):
    source = tmp_path / "fit"
    source.mkdir()
    (source / "z-early.fit").write_bytes(ride(day=1))
    (source / "a-late.fit").write_bytes(ride(day=5))
    sync(source, tmp_path / "data")
    ids = [e["id"] for e in index_of(tmp_path / "data")["activities"]]
    assert ids == [ride_id(1), ride_id(5)]


# --- zip archives as Garmin Connect delivers them ------------------------

def write_zip(path, members, mode="w"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, mode, zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def encrypt_flag(path):
    """Mark the members of an archive as encrypted."""
    data = bytearray(path.read_bytes())
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        at = data.find(signature)
        while at >= 0:
            data[at + offset] |= 1
            at = data.find(signature, at + 4)
    path.write_bytes(data)


@pytest.fixture
def garmin(tmp_path):
    """A folder with two original exports."""
    source = tmp_path / "zips"
    write_zip(source / "10000000001.zip",
              {"10000000001_ACTIVITY.fit": ride(day=1)})
    write_zip(source / "10000000002.zip",
              {"10000000002_ACTIVITY.fit": ride(day=2, sub_sport="mountain")})
    return source, tmp_path / "data"


M = "2026-11-02_0900_mountain_biking"


def no_conversion(*args):
    raise AssertionError("a file was converted")


def test_garmin_zips_get_ids_from_the_ride(garmin, monkeypatch):
    source, out = garmin
    before = snapshot(source)
    result = sync(source, out)
    assert result.added == [A, M]
    assert result.failed == result.skipped == []
    document = json.loads((out / f"activities/2026/{M}.json").read_text())
    assert document["source"]["file"] == (
        "10000000002.zip/10000000002_ACTIVITY.fit")
    monkeypatch.setattr(sync_module, "read_source", no_conversion)
    assert sync(source, out).unchanged == 2
    assert snapshot(source) == before


def test_archive_with_folders_and_other_files(garmin):
    source, out = garmin
    write_zip(source / "more.zip", {
        "x/y/10000000003_ACTIVITY.fit": ride(day=3),
        "10000000004_ACTIVITY.FIT": ride(day=4),
        "__MACOSX/x/y/._10000000003_ACTIVITY.fit": b"attributes",
        "notes.txt": b"hello"})
    result = sync(source, out)
    assert sorted(result.added) == [A, M, C, D]
    assert result.failed == result.skipped == []


def test_archive_without_a_fit_file_is_named(garmin):
    source, out = garmin
    write_zip(source / "10000000009.zip", {"10000000009_ACTIVITY.tcx": b"<x/>"})
    result = sync(source, out)
    assert result.skipped == [
        {"file": "10000000009.zip", "reason": "no_fit_file"}]
    assert result.added == [A, M] and result.failed == []


def test_damaged_and_encrypted_archives_do_not_stop_the_rest(garmin):
    source, out = garmin
    (source / "0-no-zip.zip").write_bytes(b"not a zip")
    cut = write_zip(source / "1-cut.zip", {"a.fit": ride(day=5)})
    cut.write_bytes(cut.read_bytes()[:-60])
    encrypt_flag(write_zip(source / "2-secret.zip", {"a.fit": ride(day=6)}))
    flipped = write_zip(source / "3-flipped.zip", {"a.fit": ride(day=7)})
    data = bytearray(flipped.read_bytes())
    data[200:220] = bytes(20)
    flipped.write_bytes(data)
    write_zip(source / "4-half.zip",
              {"bad.fit": b"no fit file", "good.fit": ride(day=8)})
    result = sync(source, out, jobs=2)
    assert [f["file"] for f in result.failed] == [
        "0-no-zip.zip", "1-cut.zip", "2-secret.zip/a.fit",
        "3-flipped.zip/a.fit", "4-half.zip/bad.fit"]
    assert "encrypted" in result.failed[2]["error"]
    assert sorted(result.added) == [A, M, ride_id(8)]


def test_activity_of_an_archive_that_became_unreadable_is_no_orphan(garmin):
    source, out = garmin
    sync(source, out)
    (source / "10000000001.zip").write_bytes(b"damaged")
    result = sync(source, out)
    assert [f["file"] for f in result.failed] == ["10000000001.zip"]
    assert result.orphans == [] and result.unchanged == 1


def test_two_rides_in_the_same_minute(garmin):
    source, out = garmin
    other = ride(day=1, profile_name="Other")
    write_zip(source / "10000000003.zip", {"10000000003_ACTIVITY.fit": other})
    assert sync(source, out).added == [A, M, f"{A}_2"]
    result = sync(source, out)
    assert (result.unchanged, result.failed) == (3, [])
    # Converting everything again, or losing the index, changes no id.
    assert sorted(sync(source, out, force=True).updated) == [A, f"{A}_2", M]
    (out / "index.json").unlink()
    assert sync(source, out).unchanged == 3
    entry = [e for e in index_of(out)["activities"]
             if e["id"] == f"{A}_2"][0]
    assert entry["source"]["sha256"] == hashlib.sha256(other).hexdigest()


def test_same_ride_zipped_unpacked_and_zipped_again(garmin, monkeypatch):
    source, out = garmin
    name = "2026-11-01_0900_road_biking"  # type changed in Garmin Connect
    (source / f"{name}.fit").write_bytes(ride(day=1))
    write_zip(source / "copy.zip", {"10000000001_ACTIVITY.fit": ride(day=1)})
    result = sync(source, out)
    assert result.added == [name, M]  # the name wins over the content
    assert result.skipped == [
        {"file": "10000000001.zip/10000000001_ACTIVITY.fit",
         "reason": "duplicate", "duplicate_of": name},
        {"file": "copy.zip/10000000001_ACTIVITY.fit",
         "reason": "duplicate", "duplicate_of": name}]
    assert result.failed == []
    # Copies are recognised by their hash and not converted.
    monkeypatch.setattr(sync_module, "convert_bytes", no_conversion)
    again = sync(source, out)
    assert (again.unchanged, len(again.skipped), again.failed) == (2, 2, [])
    # Without the unpacked file the zip takes its place under the same id.
    (source / f"{name}.fit").unlink()
    again = sync(source, out)
    assert (again.unchanged, len(again.skipped)) == (2, 1)
    assert again.orphans == []
    assert [e["id"] for e in index_of(out)["activities"]] == [name, M]


def test_copies_of_a_broken_file_all_fail(garmin):
    source, out = garmin
    write_zip(source / "bad.zip", {"a.fit": b"broken", "b.fit": b"broken"})
    result = sync(source, out)
    assert [f["file"] for f in result.failed] == [
        "bad.zip/a.fit", "bad.zip/b.fit"]


def test_renamed_or_moved_archive_is_not_converted_again(garmin, monkeypatch):
    source, out = garmin
    sync(source, out)
    files = snapshot(out / "activities")
    (source / "2026").mkdir()
    (source / "10000000001.zip").rename(source / "2026" / "ride one.zip")
    with monkeypatch.context() as patch:
        patch.setattr(sync_module, "convert_bytes", no_conversion)
        result = sync(source, out)
    assert result.unchanged == 2
    assert result.added == result.orphans == result.skipped == []
    assert snapshot(out / "activities") == files
    assert index_of(out)["activities"][0]["source"]["rel_path"] == (
        "2026/ride one.zip/10000000001_ACTIVITY.fit")
    monkeypatch.setattr(sync_module, "read_source", no_conversion)
    assert sync(source, out).unchanged == 2


def test_archives_that_swapped_names_keep_their_activities(garmin):
    source, out = garmin
    sync(source, out)
    one, two = source / "10000000001.zip", source / "10000000002.zip"
    one.rename(source / "tmp")
    two.rename(one)
    (source / "tmp").rename(two)
    result = sync(source, out)
    assert (result.unchanged, result.written, result.orphans) == (2, [], [])


def test_ids_of_an_older_output_folder_stay(garmin, monkeypatch):
    """Version 2.0.0 took every id from the file name."""
    source, out = garmin
    monkeypatch.setattr(
        "fitzones.document.activity_id",
        lambda name, *rest: name.rsplit("/", 1)[-1].rsplit(".", 1)[0])
    old = ["10000000001_ACTIVITY", "10000000002_ACTIVITY"]
    assert sync(source, out).added == old
    monkeypatch.undo()
    files = snapshot(out / "activities")

    result = sync(source, out)
    assert (result.unchanged, result.written) == (2, [])
    assert snapshot(out / "activities") == files

    (out / "index.json").unlink()
    assert sync(source, out).unchanged == 2
    assert sync(source, out, force=True).updated == old
    assert [e["id"] for e in index_of(out)["activities"]] == old
    for path in Store(out).activity_files():
        document = json.loads(path.read_text())
        assert document["id"] == path.stem
        assert validation_errors(document) == []


# --- command line --------------------------------------------------------

def test_cli_sync_text_output(dirs, capsys):
    source, out = dirs
    (source / "broken.fit").write_bytes(b"nope")
    code = main(["sync", "--source", str(source), "--out", str(out),
                 "--jobs", "1"])
    captured = capsys.readouterr()
    assert code == 1
    assert "added    " + A in captured.out
    assert "failed   broken.fit" in captured.out
    assert captured.out.strip().splitlines()[-1] == (
        "3 added, 0 updated, 0 unchanged, 0 skipped, 1 failed, 0 orphans")
    assert "converted 4 of 4" in captured.err


def test_cli_sync_json_shape(dirs, capsys):
    source, out = dirs
    code = main(["sync", "--source", str(source), "--out", str(out),
                 "--json", "--quiet"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    data = json.loads(captured.out)
    assert list(data) == ["source", "out", "added", "updated", "unchanged",
                          "skipped", "failed", "orphans", "written"]
    assert data["added"] == [A, B, C]
    assert data["unchanged"] == 0
    assert data["written"][0] == f"activities/2026/{A}.json"


def test_cli_sync_dry_run(dirs, capsys):
    source, out = dirs
    assert main(["sync", "--source", str(source), "--out", str(out),
                 "--dry-run", "--quiet"]) == 0
    assert "would be added    " + A in capsys.readouterr().out
    assert not out.exists()


def test_cli_sync_without_source_exits_2(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FITZONES_SOURCE", raising=False)
    assert main(["sync"]) == 2
    assert "no source folder" in capsys.readouterr().err


def test_cli_sync_missing_source_exits_2(tmp_path, capsys):
    assert main(["sync", "--source", str(tmp_path / "nope"),
                 "--out", str(tmp_path / "data")]) == 2


def test_cli_sync_output_inside_source_is_refused(dirs, capsys):
    source, _ = dirs
    assert main(["sync", "--source", str(source),
                 "--out", str(source / "data")]) == 2
    assert "must not be" in capsys.readouterr().err
    assert not (source / "data").exists()


def test_cli_sync_uses_environment_and_config(dirs, tmp_path, capsys,
                                              monkeypatch):
    source, out = dirs
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FITZONES_SOURCE", str(source))
    (tmp_path / "fitzones.toml").write_text('out = "from-config"\njobs = 1\n')
    assert main(["sync", "--quiet"]) == 0
    assert (tmp_path / "from-config" / "index.json").is_file()

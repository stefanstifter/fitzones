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
    assert result.added == ["a", "b", "c"]
    assert result.updated == [] and result.failed == []
    assert result.unchanged == 0
    assert result.written == [
        "activities/2026/a.json", "activities/2026/b.json",
        "activities/2026/c.json"]
    for rel in result.written:
        document = json.loads((out / rel).read_text())
        assert validation_errors(document) == []
    index = index_of(out)
    assert index["index_version"] == 1
    assert [e["id"] for e in index["activities"]] == ["a", "b", "c"]
    entry = index["activities"][0]
    assert entry["path"] == "activities/2026/a.json"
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


def test_changed_content_is_updated(dirs):
    source, out = dirs
    sync(source, out)
    (source / "b.fit").write_bytes(ride(day=2, hour=10))
    result = sync(source, out)
    assert result.updated == ["b"]
    assert result.added == []
    assert result.unchanged == 2
    document = json.loads((out / "activities/2026/b.json").read_text())
    assert document["activity"]["start_time_utc"] == "2026-11-02T10:00:00Z"


def test_touched_file_with_the_same_content_stays_unchanged(dirs):
    source, out = dirs
    sync(source, out)
    written = (out / "activities/2026/a.json").stat().st_mtime_ns
    os.utime(source / "a.fit", ns=(1, 1))
    result = sync(source, out)
    assert result.unchanged == 3 and result.updated == []
    assert (out / "activities/2026/a.json").stat().st_mtime_ns == written
    # The new time is remembered, so the next run does not hash again.
    entry = index_of(out)["activities"][0]
    assert entry["source"]["mtime_ns"] == 1


def test_new_file_among_old_ones(dirs):
    source, out = dirs
    sync(source, out)
    (source / "sub").mkdir()
    (source / "sub" / "d.fit").write_bytes(ride(day=4))
    result = sync(source, out)
    assert result.added == ["d"]
    assert result.unchanged == 3
    entry = [e for e in index_of(out)["activities"] if e["id"] == "d"][0]
    assert entry["source"]["rel_path"] == "sub/d.fit"


def test_broken_file_fails_while_the_rest_succeeds(dirs):
    source, out = dirs
    (source / "broken.fit").write_bytes(b"not a fit file")
    result = sync(source, out)
    assert result.added == ["a", "b", "c"]
    assert [f["file"] for f in result.failed] == ["broken.fit"]
    assert result.failed[0]["error"]
    assert not (out / "activities/2026/broken.json").exists()


def test_broken_update_keeps_the_old_activity_file(dirs):
    source, out = dirs
    sync(source, out)
    before = (out / "activities/2026/a.json").read_bytes()
    (source / "a.fit").write_bytes(b"now broken")
    result = sync(source, out)
    assert [f["file"] for f in result.failed] == ["a.fit"]
    assert (out / "activities/2026/a.json").read_bytes() == before
    assert "a" in [e["id"] for e in index_of(out)["activities"]]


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
    assert result.added == ["a", "b", "c"]
    assert result.skipped == [{"file": "copy-of-a.fit", "reason": "duplicate",
                               "duplicate_of": "a"}]
    assert not (out / "activities/2026/copy-of-a.json").exists()


def test_same_id_with_other_content_gets_a_number(dirs):
    source, out = dirs
    (source / "sub").mkdir()
    (source / "sub" / "a.fit").write_bytes(ride(day=20))
    result = sync(source, out)
    assert result.added == ["a", "b", "c", "a_2"]
    assert result.failed == []
    document = json.loads((out / "activities/2026/a.json").read_text())
    assert document["source"]["file"] == "a.fit"
    document = json.loads((out / "activities/2026/a_2.json").read_text())
    assert document["id"] == "a_2"
    assert document["source"]["file"] == "sub/a.fit"
    assert validation_errors(document) == []


def test_removed_source_is_reported_as_orphan_and_kept(dirs):
    source, out = dirs
    sync(source, out)
    (source / "b.fit").unlink()
    result = sync(source, out)
    assert result.orphans == ["b"]
    assert (out / "activities/2026/b.json").is_file()
    assert "b" in [e["id"] for e in index_of(out)["activities"]]
    assert sync(source, out).orphans == ["b"]


def test_force_converts_everything_again(dirs):
    source, out = dirs
    sync(source, out)
    result = sync(source, out, force=True)
    assert result.updated == ["a", "b", "c"]
    assert result.unchanged == 0


def test_dry_run_writes_nothing(dirs):
    source, out = dirs
    result = sync(source, out, dry_run=True)
    assert result.added == ["a", "b", "c"]
    assert not out.exists()
    sync(source, out)
    before = snapshot(out)
    (source / "d.fit").write_bytes(ride(day=4))
    (source / "a.fit").write_bytes(ride(day=1, hour=11))
    result = sync(source, out, dry_run=True)
    assert result.added == ["d"] and result.updated == ["a"]
    assert snapshot(out) == before


def test_old_compute_version_is_converted_again(dirs, monkeypatch):
    source, out = dirs
    sync(source, out)
    monkeypatch.setattr(sync_module, "COMPUTE_VERSION",
                        fitzones.COMPUTE_VERSION + 1)
    result = sync(source, out)
    assert result.updated == ["a", "b", "c"]


def test_old_schema_version_is_converted_again(dirs, monkeypatch):
    source, out = dirs
    sync(source, out)
    monkeypatch.setattr(sync_module, "SCHEMA_VERSION",
                        fitzones.SCHEMA_VERSION + 1)
    assert sync(source, out).updated == ["a", "b", "c"]


def test_missing_activity_file_is_converted_again(dirs):
    source, out = dirs
    sync(source, out)
    (out / "activities/2026/b.json").unlink()
    result = sync(source, out)
    assert result.updated == ["b"]
    assert (out / "activities/2026/b.json").is_file()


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
    assert result.added == ["a", "b", "c", "z2", "z1"]
    assert (archive_path.read_bytes(), archive_path.stat().st_mtime_ns) == before
    assert sorted(p.name for p in source.iterdir()) == [
        "a.fit", "b.fit", "c.FIT", "export.zip"]
    document = json.loads((out / "activities/2026/z2.json").read_text())
    assert document["source"]["file"] == "export.zip/inner/z2.FIT"
    assert sync(source, out).unchanged == 5


def test_broken_archive_is_reported(dirs):
    source, out = dirs
    (source / "bad.zip").write_bytes(b"not a zip")
    result = sync(source, out)
    assert [f["file"] for f in result.failed] == ["bad.zip"]
    assert result.added == ["a", "b", "c"]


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
        "activities/2026/nye-utc.json", "activities/2027/nye.json"]


def test_parallel_run_gives_the_same_result(dirs, tmp_path):
    source, out = dirs
    sync(source, out)
    other = tmp_path / "data-parallel"
    result = sync(source, other, jobs=2)
    assert result.added == ["a", "b", "c"]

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
    assert ids == ["z-early", "a-late"]


# --- command line --------------------------------------------------------

def test_cli_sync_text_output(dirs, capsys):
    source, out = dirs
    (source / "broken.fit").write_bytes(b"nope")
    code = main(["sync", "--source", str(source), "--out", str(out),
                 "--jobs", "1"])
    captured = capsys.readouterr()
    assert code == 1
    assert "added    a" in captured.out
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
    assert data["added"] == ["a", "b", "c"]
    assert data["unchanged"] == 0
    assert data["written"][0] == "activities/2026/a.json"


def test_cli_sync_dry_run(dirs, capsys):
    source, out = dirs
    assert main(["sync", "--source", str(source), "--out", str(out),
                 "--dry-run", "--quiet"]) == 0
    assert "would be added    a" in capsys.readouterr().out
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

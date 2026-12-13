import json
import zipfile

import jsonschema

import fitbuilder as fb
from fitzones.cli import main
from fitzones.schema import load_schema, schema_text, validation_errors


def write_fit(tmp_path, name="ride.fit", data=None):
    path = tmp_path / name
    path.write_bytes(data if data is not None else fb.build_activity())
    return path


def test_convert_to_standard_output(tmp_path, capsys):
    path = write_fit(tmp_path)
    assert main(["convert", str(path)]) == 0
    out = capsys.readouterr().out
    document = json.loads(out)
    assert document["id"] == "2026-01-01_1100_gravel_cycling"
    assert validation_errors(document) == []


def test_convert_to_a_file(tmp_path, capsys):
    path = write_fit(tmp_path)
    target = tmp_path / "out" / "ride.json"
    assert main(["convert", str(path), "-o", str(target)]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "wrote" in captured.err
    assert json.loads(target.read_text())["id"] == "2026-01-01_1100_gravel_cycling"


def test_convert_quiet(tmp_path, capsys):
    path = write_fit(tmp_path)
    assert main(["convert", str(path), "-o", str(tmp_path / "a.json"),
                 "--quiet"]) == 0
    assert capsys.readouterr().err == ""


def test_convert_does_not_change_the_source(tmp_path):
    path = write_fit(tmp_path)
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    main(["convert", str(path), "-o", str(tmp_path / "a.json")])
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_convert_broken_file_exits_1(tmp_path, capsys):
    path = write_fit(tmp_path, data=b"this is not a fit file")
    assert main(["convert", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot be read as FIT" in captured.err


def test_convert_non_activity_exits_1(tmp_path, capsys):
    path = write_fit(tmp_path, data=fb.build_activity(session=None))
    assert main(["convert", str(path)]) == 1
    assert "not an activity" in capsys.readouterr().err


def test_convert_missing_file_exits_1(tmp_path, capsys):
    assert main(["convert", str(tmp_path / "nope.fit")]) == 1
    assert "cannot read" in capsys.readouterr().err


def write_zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def test_convert_a_zip_with_one_fit_file(tmp_path, capsys):
    path = write_zip(tmp_path / "10000000001.zip", {
        "in/10000000001_ACTIVITY.fit": fb.build_activity(),
        "notes.txt": b"hello"})
    assert main(["convert", str(path)]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["id"] == "2026-01-01_1100_gravel_cycling"
    assert document["source"]["file"] == (
        "10000000001.zip/in/10000000001_ACTIVITY.fit")
    assert validation_errors(document) == []


def test_convert_a_zip_with_none_or_several_fit_files_exits_1(
        tmp_path, capsys):
    none = write_zip(tmp_path / "none.zip", {"notes.txt": b"hello"})
    two = write_zip(tmp_path / "two.zip", {"a.fit": b"1", "b.fit": b"2"})
    for path, count in ((none, 0), (two, 2)):
        assert main(["convert", str(path)]) == 1
        assert f"{count} FIT files" in capsys.readouterr().err


def test_convert_a_broken_zip_exits_1(tmp_path, capsys):
    path = write_fit(tmp_path, "bad.zip", b"not a zip")
    assert main(["convert", str(path)]) == 1
    assert "cannot read" in capsys.readouterr().err


def test_convert_without_file_exits_2(capsys):
    assert main(["convert"]) == 2


def test_schema_prints_the_packaged_file(capsys):
    assert main(["schema"]) == 0
    out = capsys.readouterr().out
    assert out == schema_text()
    schema = json.loads(out)
    assert schema == load_schema()
    jsonschema.Draft202012Validator.check_schema(schema)

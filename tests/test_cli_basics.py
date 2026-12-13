import subprocess
import sys

from fitzones import COMPUTE_VERSION, SCHEMA_VERSION, __version__
from fitzones.cli import main


def test_version_prints_three_versions(capsys):
    assert main(["--version"]) == 0
    out = capsys.readouterr().out
    assert __version__ in out
    assert f"schema {SCHEMA_VERSION}" in out
    assert f"compute {COMPUTE_VERSION}" in out


def test_unknown_command_exits_2(capsys):
    assert main(["frobnicate"]) == 2


def test_no_command_exits_2(capsys):
    assert main([]) == 2


def test_python_dash_m_works():
    result = subprocess.run(
        [sys.executable, "-m", "fitzones", "--version"],
        capture_output=True, text=True,
    )
    assert result.returncode == 0
    assert "fitzones" in result.stdout

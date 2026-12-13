"""Settings from command line flags, environment and fitzones.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_FILE = "fitzones.toml"
DEFAULT_OUT = "data"


class UsageError(Exception):
    """Wrong usage or configuration; ends the command with exit code 2."""


@dataclass(frozen=True)
class Settings:
    source: Path | None
    out: Path
    jobs: int


def _read_config(path: Path) -> dict:
    try:
        with open(path, "rb") as file:
            data = tomllib.load(file)
    except OSError as exc:
        raise UsageError(f"cannot read {path}: {exc.strerror}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise UsageError(f"{path} is not valid TOML: {exc}") from exc
    unknown = set(data) - {"source", "out", "jobs"}
    if unknown:
        raise UsageError(
            f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")
    return data


def _jobs(value, origin: str) -> int:
    try:
        jobs = int(value)
    except (TypeError, ValueError):
        raise UsageError(f"{origin}: jobs must be a whole number") from None
    if jobs < 1:
        raise UsageError(f"{origin}: jobs must be at least 1")
    return jobs


def load_settings(
    *,
    source: str | None = None,
    out: str | None = None,
    jobs: int | None = None,
    config: str | None = None,
    env: dict | None = None,
    cwd: Path | None = None,
) -> Settings:
    """Precedence: flag, environment, configuration file, default."""
    env = os.environ if env is None else env
    cwd = Path.cwd() if cwd is None else Path(cwd)

    file_settings: dict = {}
    if config is not None:
        file_settings = _read_config(Path(config))
    elif (cwd / CONFIG_FILE).is_file():
        file_settings = _read_config(cwd / CONFIG_FILE)

    def pick(flag, env_name, key):
        if flag is not None:
            return flag
        if env.get(env_name):
            return env[env_name]
        return file_settings.get(key)

    source_value = pick(source, "FITZONES_SOURCE", "source")
    out_value = pick(out, "FITZONES_OUT", "out") or DEFAULT_OUT

    if jobs is not None:
        job_count = _jobs(jobs, "--jobs")
    elif "jobs" in file_settings:
        job_count = _jobs(file_settings["jobs"], CONFIG_FILE)
    else:
        job_count = os.cpu_count() or 1

    return Settings(
        source=None if source_value is None else (cwd / str(source_value)),
        out=cwd / str(out_value),
        jobs=job_count,
    )


def check_out_is_outside_source(source: Path, out: Path) -> None:
    """The package never writes into the folder it reads from."""
    source_real = source.resolve()
    out_real = out.resolve()
    if out_real == source_real or source_real in out_real.parents:
        raise UsageError(
            f"the output folder ({out}) must not be the source folder "
            f"or lie inside it ({source})")

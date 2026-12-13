"""Deterministic JSON writer, atomic file write, reader."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def dumps_document(document: dict) -> str:
    """Compact JSON with one top-level member per line.

    The first lines of a file show the summary; the long series is last.
    """
    lines = [
        f"{json.dumps(key)}:"
        f"{json.dumps(value, separators=(',', ':'), ensure_ascii=False, allow_nan=False)}"
        for key, value in document.items()
    ]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def _umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def write_text_atomic(path: Path, text: str) -> None:
    """Write next to the target, flush to disk, then rename over it."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        # mkstemp creates the file for the owner only; give it the ordinary
        # permissions of a new file instead.
        os.fchmod(handle, 0o666 & ~_umask())
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


def write_document(path: Path, document: dict) -> None:
    write_text_atomic(path, dumps_document(document))


def read_json(path: Path):
    with open(path, encoding="utf-8") as file:
        return json.load(file)

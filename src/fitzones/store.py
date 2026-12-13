"""The output directory: activity files and index.json."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fitzones import GENERATOR
from fitzones.jsonio import read_json, write_text_atomic

INDEX_VERSION = 1
INDEX_FILE = "index.json"
ACTIVITIES_DIR = "activities"
EXPORT_DIR = "export"


def activity_rel_path(document: dict) -> str:
    """activities/<year of the local start>/<id>.json"""
    activity = document["activity"]
    start = activity.get("start_time_local") or activity["start_time_utc"]
    return f"{ACTIVITIES_DIR}/{start[:4]}/{document['id']}.json"


def entry_from_document(
    document: dict, *, rel_path: str | None = None, mtime_ns: int = 0
) -> dict:
    """The index entry for a document."""
    source = document["source"]
    activity = document["activity"]
    summary = document["summary"]
    hr = summary.get("hr")
    power = summary.get("power")
    return {
        "id": document["id"],
        "path": activity_rel_path(document),
        "source": {
            "rel_path": rel_path if rel_path is not None else source["file"],
            "size_bytes": source["size_bytes"],
            "mtime_ns": mtime_ns,
            "sha256": source["sha256"],
        },
        "schema_version": document["schema_version"],
        "compute_version": source["compute_version"],
        "start_time_utc": activity["start_time_utc"],
        "start_time_local": activity["start_time_local"],
        "sport": activity["sport"],
        "sub_sport": activity["sub_sport"],
        "timer_time_s": activity["timer_time_s"],
        "distance_m": activity["distance_m"],
        "ascent_m": activity["ascent_m"],
        "avg_hr": hr["avg"] if hr else None,
        "avg_power_w": power["avg_w"] if power else None,
        "normalized_power_w": power["normalized_w"] if power else None,
        "has_hr": hr is not None,
        "has_power": power is not None,
        "flags": list(document["flags"]),
    }


def sort_entries(entries: list[dict]) -> list[dict]:
    return sorted(entries, key=lambda e: (e["start_time_utc"], e["id"]))


class Store:
    def __init__(self, out: Path):
        self.out = Path(out)

    @property
    def index_path(self) -> Path:
        return self.out / INDEX_FILE

    @property
    def activities_dir(self) -> Path:
        return self.out / ACTIVITIES_DIR

    def path_of(self, entry: dict) -> Path:
        return self.out / entry["path"]

    def activity_files(self) -> list[Path]:
        if not self.activities_dir.is_dir():
            return []
        return sorted(self.activities_dir.glob("*/*.json"))

    def read_index_file(self) -> list[dict] | None:
        """The entries of index.json, or None if it is missing or unusable."""
        try:
            data = read_json(self.index_path)
        except (OSError, ValueError):
            return None
        if (not isinstance(data, dict)
                or data.get("index_version") != INDEX_VERSION
                or not isinstance(data.get("activities"), list)):
            return None
        return data["activities"]

    def rebuild_entries(self) -> tuple[list[dict], list[tuple[Path, str]]]:
        """Entries read from the activity files, and the files that failed."""
        entries, problems = [], []
        for path in self.activity_files():
            try:
                entries.append(entry_from_document(read_json(path)))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                problems.append((path, f"{type(exc).__name__}: {exc}"))
        return sort_entries(entries), problems

    def load_entries(self) -> list[dict]:
        """The index, rebuilt from the activity files if it is unusable."""
        entries = self.read_index_file()
        if entries is None:
            entries, _ = self.rebuild_entries()
        return entries

    def save_index(self, entries: list[dict]) -> None:
        data = {
            "index_version": INDEX_VERSION,
            "generator": GENERATOR,
            "updated_at": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"),
        }
        lines = [json.dumps(entry, separators=(",", ":"), ensure_ascii=False)
                 for entry in sort_entries(entries)]
        head = json.dumps(data, separators=(",", ":"))[:-1]
        body = ",\n".join(lines)
        text = f'{head},"activities":[\n{body}\n]}}\n' if lines else (
            f'{head},"activities":[]}}\n')
        write_text_atomic(self.index_path, text)

    def read_document(self, entry: dict) -> dict:
        return read_json(self.path_of(entry))

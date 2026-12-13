"""Source scan, change detection and conversion of new or changed files."""

from __future__ import annotations

import hashlib
import os
import zipfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fitzones import COMPUTE_VERSION, SCHEMA_VERSION
from fitzones.document import convert_bytes
from fitzones.fitreader import FitReadError, NotAnActivity
from fitzones.jsonio import dumps_document, write_text_atomic
from fitzones.store import Store, entry_from_document


@dataclass(frozen=True)
class SourceFile:
    rel_path: str  # "sub/ride.fit" or "sub/export.zip/ride.fit"
    path: str  # the file on disk (the archive for archive members)
    member: str | None  # name inside the archive
    size_bytes: int
    mtime_ns: int


@dataclass
class SyncResult:
    source: str
    out: str
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: int = 0
    skipped: list[dict] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    written: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "source": self.source, "out": self.out,
            "added": self.added, "updated": self.updated,
            "unchanged": self.unchanged, "skipped": self.skipped,
            "failed": self.failed, "orphans": self.orphans,
            "written": self.written,
        }


def scan_source(source: Path) -> tuple[list[SourceFile], list[dict]]:
    """Every .fit file below the folder, including those inside .zip files.

    Symbolic links are not followed. Returns the files in path order and the
    archives that could not be opened.
    """
    files: list[SourceFile] = []
    failed: list[dict] = []
    for folder, dirs, names in os.walk(source, followlinks=False):
        dirs[:] = sorted(d for d in dirs
                         if not os.path.islink(os.path.join(folder, d)))
        for name in sorted(names):
            path = os.path.join(folder, name)
            lower = name.lower()
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            rel = Path(path).relative_to(source).as_posix()
            stat = os.stat(path)
            if lower.endswith(".fit"):
                files.append(SourceFile(rel, path, None, stat.st_size,
                                        stat.st_mtime_ns))
            elif lower.endswith(".zip"):
                try:
                    with zipfile.ZipFile(path) as archive:
                        for member in sorted(archive.infolist(),
                                             key=lambda m: m.filename):
                            if (member.is_dir() or not
                                    member.filename.lower().endswith(".fit")):
                                continue
                            files.append(SourceFile(
                                f"{rel}/{member.filename}", path,
                                member.filename, member.file_size,
                                stat.st_mtime_ns))
                except (zipfile.BadZipFile, OSError) as exc:
                    failed.append({"file": rel,
                                   "error": f"cannot open archive: {exc}"})
    files.sort(key=lambda f: f.rel_path)
    return files, failed


def read_source(source_file: SourceFile) -> bytes:
    """The bytes of a source file. The source is only ever opened to read."""
    if source_file.member is None:
        with open(source_file.path, "rb") as file:
            return file.read()
    with zipfile.ZipFile(source_file.path) as archive:
        return archive.read(source_file.member)


def _convert_task(task: tuple[SourceFile, str | None]) -> dict:
    """Runs in a worker process. Returns plain data only."""
    source_file, known_sha256 = task
    result = {"rel_path": source_file.rel_path}
    try:
        data = read_source(source_file)
    except (OSError, zipfile.BadZipFile, KeyError) as exc:
        return {**result, "status": "failed", "error": f"cannot read: {exc}"}
    sha256 = hashlib.sha256(data).hexdigest()
    result["sha256"] = sha256
    if known_sha256 is not None and sha256 == known_sha256:
        return {**result, "status": "same"}
    try:
        document = convert_bytes(data, source_file.rel_path)
    except NotAnActivity as exc:
        return {**result, "status": "not_activity", "error": str(exc)}
    except FitReadError as exc:
        return {**result, "status": "failed", "error": str(exc)}
    except Exception as exc:  # one bad file must not stop the run
        return {**result, "status": "failed",
                "error": f"{type(exc).__name__}: {exc}"}
    entry = entry_from_document(
        document, rel_path=source_file.rel_path,
        mtime_ns=source_file.mtime_ns)
    return {**result, "status": "converted", "entry": entry,
            "text": dumps_document(document)}


def _is_current(entry: dict) -> bool:
    return (entry.get("schema_version") == SCHEMA_VERSION
            and entry.get("compute_version") == COMPUTE_VERSION)


def sync(
    source: Path,
    out: Path,
    *,
    jobs: int = 1,
    force: bool = False,
    dry_run: bool = False,
    progress=None,
) -> SyncResult:
    """Convert new or changed FIT files below ``source`` into ``out``."""
    store = Store(out)
    result = SyncResult(source=str(source), out=str(out))
    files, archive_failures = scan_source(source)
    result.failed.extend(archive_failures)

    entries = store.load_entries()
    by_rel_path = {e["source"]["rel_path"]: e for e in entries}

    # Decide per file without reading it where possible.
    tasks: list[tuple[SourceFile, str | None]] = []
    for source_file in files:
        entry = by_rel_path.get(source_file.rel_path)
        if entry is None or force:
            tasks.append((source_file, None))
            continue
        present = store.path_of(entry).is_file()
        if not _is_current(entry) or not present:
            tasks.append((source_file, None))
        elif (entry["source"]["size_bytes"] == source_file.size_bytes
              and entry["source"]["mtime_ns"] == source_file.mtime_ns):
            result.unchanged += 1
        else:
            tasks.append((source_file, entry["source"]["sha256"]))

    # Convert.
    if jobs > 1 and len(tasks) > 1:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            outcomes = []
            for outcome in pool.map(_convert_task, tasks, chunksize=4):
                outcomes.append(outcome)
                if progress:
                    progress(len(outcomes), len(tasks))
    else:
        outcomes = []
        for task in tasks:
            outcomes.append(_convert_task(task))
            if progress:
                progress(len(outcomes), len(tasks))

    # Apply the outcomes in path order.
    by_id = {e["id"]: e for e in entries}
    by_hash = {e["source"]["sha256"]: e for e in entries}
    source_of = {f.rel_path: f for f in files}
    for outcome in outcomes:
        rel_path = outcome["rel_path"]
        status = outcome["status"]
        old_entry = by_rel_path.get(rel_path)
        if status == "failed":
            result.failed.append({"file": rel_path, "error": outcome["error"]})
        elif status == "not_activity":
            result.skipped.append({"file": rel_path, "reason": "not_activity"})
        elif status == "same":
            # Touched but not changed: remember the new size and time.
            source_file = source_of[rel_path]
            old_entry["source"]["size_bytes"] = source_file.size_bytes
            old_entry["source"]["mtime_ns"] = source_file.mtime_ns
            result.unchanged += 1
        else:
            entry = outcome["entry"]
            twin = by_hash.get(outcome["sha256"])
            if twin is not None and twin["source"]["rel_path"] != rel_path:
                result.skipped.append({
                    "file": rel_path, "reason": "duplicate",
                    "duplicate_of": twin["id"]})
                continue
            holder = by_id.get(entry["id"])
            if holder is not None and holder["source"]["rel_path"] != rel_path:
                result.failed.append({
                    "file": rel_path,
                    "error": f"duplicate id {entry['id']} "
                             f"(already used by {holder['source']['rel_path']})"})
                continue
            if not dry_run:
                write_text_atomic(out / entry["path"], outcome["text"])
                if old_entry is not None and old_entry["path"] != entry["path"]:
                    (out / old_entry["path"]).unlink(missing_ok=True)
            if old_entry is not None:
                by_hash.pop(old_entry["source"]["sha256"], None)
                result.updated.append(entry["id"])
            else:
                result.added.append(entry["id"])
            result.written.append(entry["path"])
            by_rel_path[rel_path] = entry
            by_id[entry["id"]] = entry
            by_hash[outcome["sha256"]] = entry

    scanned = {f.rel_path for f in files}
    result.orphans = sorted(
        e["id"] for rel, e in by_rel_path.items() if rel not in scanned)
    result.failed.sort(key=lambda f: f["file"])

    if not dry_run and (tasks or not store.index_path.is_file()):
        store.save_index(list(by_rel_path.values()))
    return result

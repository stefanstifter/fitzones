"""Source scan, change detection and conversion of new or changed files."""

from __future__ import annotations

import hashlib
import json
import os
import zipfile
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from fitzones import COMPUTE_VERSION, SCHEMA_VERSION
from fitzones.document import convert_bytes
from fitzones.fitreader import FitReadError, NotAnActivity
from fitzones.ids import free_id, id_from_name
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


def scan_source(
    source: Path,
) -> tuple[list[SourceFile], list[dict], list[str]]:
    """Every .fit file below the folder, including those inside .zip files.

    Symbolic links are not followed. Returns the files in path order, the
    archives that could not be opened and the archives without a FIT file.
    """
    files: list[SourceFile] = []
    failed: list[dict] = []
    empty: list[str] = []
    for folder, dirs, names in os.walk(source, followlinks=False):
        dirs[:] = sorted(d for d in dirs
                         if not os.path.islink(os.path.join(folder, d)))
        for name in sorted(names):
            path = os.path.join(folder, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            rel = Path(path).relative_to(source).as_posix()
            stat = os.stat(path)
            if is_fit_name(name):
                files.append(SourceFile(rel, path, None, stat.st_size,
                                        stat.st_mtime_ns))
            elif name.lower().endswith(".zip"):
                try:
                    members = fit_members(path)
                except Exception as exc:  # damaged archives raise many types
                    failed.append({"file": rel,
                                   "error": f"cannot open archive: {exc}"})
                    continue
                if not members:
                    empty.append(rel)
                files += [SourceFile(f"{rel}/{member.filename}", path,
                                     member.filename, member.file_size,
                                     stat.st_mtime_ns)
                          for member in members]
    files.sort(key=lambda f: f.rel_path)
    return files, failed, empty


def is_fit_name(name: str) -> bool:
    """Whether a file name is that of a FIT file.

    macOS stores attributes of ride.fit as ._ride.fit; that is not one.
    """
    base = name.rsplit("/", 1)[-1]
    return base.lower().endswith(".fit") and not base.startswith("._")


def fit_members(path: str | Path) -> list[zipfile.ZipInfo]:
    """The FIT files inside an archive, in any of its folders."""
    with zipfile.ZipFile(path) as archive:
        # An archive can hold a name twice; reading by name gives the last.
        members = {m.filename: m for m in archive.infolist()
                   if not m.is_dir() and is_fit_name(m.filename)}
    return [members[name] for name in sorted(members)]


def read_source(source_file: SourceFile) -> bytes:
    """The bytes of a source file. The source is only ever opened to read."""
    if source_file.member is None:
        with open(source_file.path, "rb") as file:
            return file.read()
    with zipfile.ZipFile(source_file.path) as archive:
        return archive.read(source_file.member)


def _convert_task(source_file: SourceFile) -> dict:
    """Runs in a worker process. Returns plain data only."""
    try:
        data = read_source(source_file)
        document = convert_bytes(data, source_file.rel_path)
    except NotAnActivity as exc:
        return {"status": "not_activity", "error": str(exc)}
    except FitReadError as exc:
        return {"status": "failed", "error": str(exc)}
    except Exception as exc:  # one bad file must not stop the run
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    entry = entry_from_document(
        document, rel_path=source_file.rel_path,
        mtime_ns=source_file.mtime_ns)
    return {"status": "converted", "entry": entry,
            "text": dumps_document(document)}


def _convert_all(tasks: list[SourceFile], jobs: int, progress) -> list[dict]:
    outcomes = []
    with (ProcessPoolExecutor(max_workers=jobs)
          if jobs > 1 and len(tasks) > 1 else nullcontext()) as pool:
        results = (pool.map(_convert_task, tasks, chunksize=4) if pool
                   else map(_convert_task, tasks))
        for outcome in results:
            outcomes.append(outcome)
            if progress:
                progress(len(outcomes), len(tasks))
    return outcomes


def _with_id(outcome: dict, activity: str) -> tuple[dict, str]:
    """Index entry and file text of a converted ride under the given id."""
    if outcome["entry"]["id"] == activity:
        return outcome["entry"], outcome["text"]
    document = json.loads(outcome["text"])
    document["id"] = activity
    source = outcome["entry"]["source"]
    entry = entry_from_document(document, rel_path=source["rel_path"],
                                mtime_ns=source["mtime_ns"])
    return entry, dumps_document(document)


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
    files, archive_failures, empty_archives = scan_source(source)
    result.failed.extend(archive_failures)
    result.skipped.extend({"file": rel, "reason": "no_fit_file"}
                          for rel in empty_archives)
    # Files named like an id come first: where two files compete for an
    # activity or an id, the one with the name gets it.
    files.sort(key=lambda f: (id_from_name(f.rel_path) is None, f.rel_path))

    entries = store.load_entries()
    by_hash = {e["source"]["sha256"]: e for e in entries}
    by_id = {e["id"]: e for e in entries}
    at_path: dict[str, list[dict]] = {}
    for entry in entries:
        at_path.setdefault(entry["source"]["rel_path"], []).append(entry)

    def is_done(entry: dict) -> bool:
        return (not force and _is_current(entry)
                and store.path_of(entry).is_file())

    # The content hash of every file; known files are not opened for it.
    hashed: list[tuple[SourceFile, str]] = []
    opened = 0
    for source_file in files:
        known = next(
            (e for e in at_path.get(source_file.rel_path, [])
             if e["source"]["size_bytes"] == source_file.size_bytes
             and e["source"]["mtime_ns"] == source_file.mtime_ns
             and is_done(e)), None)
        if known is not None:
            hashed.append((source_file, known["source"]["sha256"]))
            continue
        opened += 1
        try:
            data = read_source(source_file)
        except Exception as exc:  # damaged archives raise many types
            result.failed.append({"file": source_file.rel_path,
                                  "error": f"cannot read: {exc}"})
            continue
        hashed.append((source_file, hashlib.sha256(data).hexdigest()))

    # Each content has one file that stands for it: the one in the index if it
    # is still there, else the first. All others are copies.
    owner: dict[str, SourceFile] = {}
    for source_file, sha256 in hashed:
        entry = by_hash.get(sha256)
        if sha256 not in owner or (
                entry is not None
                and entry["source"]["rel_path"] == source_file.rel_path):
            owner[sha256] = source_file

    tasks: list[tuple[SourceFile, str]] = []
    copies: list[tuple[SourceFile, str]] = []
    for source_file, sha256 in hashed:
        entry = by_hash.get(sha256)
        if owner[sha256] is not source_file:
            copies.append((source_file, sha256))
        elif entry is None or not is_done(entry):
            tasks.append((source_file, sha256))
        else:
            # Known content, possibly touched, renamed or moved.
            entry["source"].update(rel_path=source_file.rel_path,
                                   size_bytes=source_file.size_bytes,
                                   mtime_ns=source_file.mtime_ns)
            result.unchanged += 1

    outcomes = _convert_all([f for f, _ in tasks], jobs, progress)
    problems: dict[str, dict] = {}  # by hash
    for (source_file, sha256), outcome in zip(tasks, outcomes):
        if outcome["status"] != "converted":
            problems[sha256] = outcome
            _report_problem(result, source_file, outcome)
            continue
        new = outcome["entry"]
        # The activity to write again: the same content, or the same ride
        # with other content in the same place. An activity keeps its id.
        old = by_hash.get(sha256) or next(
            (e for e in at_path.get(source_file.rel_path, [])
             if e["source"]["sha256"] not in owner
             and (e["start_time_utc"] == new["start_time_utc"]
                  or e["id"] == new["id"])), None)
        entry, text = _with_id(
            outcome, old["id"] if old else free_id(new["id"], by_id))
        if not dry_run:
            write_text_atomic(out / entry["path"], text)
            if old is not None and old["path"] != entry["path"]:
                (out / old["path"]).unlink(missing_ok=True)
        (result.added if old is None else result.updated).append(entry["id"])
        result.written.append(entry["path"])
        by_id[entry["id"]] = entry
        by_hash[sha256] = entry

    for source_file, sha256 in copies:
        if sha256 in by_hash:
            result.skipped.append({
                "file": source_file.rel_path, "reason": "duplicate",
                "duplicate_of": by_hash[sha256]["id"]})
        else:
            _report_problem(result, source_file, problems[sha256])

    # An activity whose file is there but unreadable is not an orphan.
    failed = {f["file"] for f in result.failed}
    result.orphans = sorted(
        e["id"] for e in by_id.values()
        if e["source"]["sha256"] not in owner
        and e["source"]["rel_path"] not in failed
        and not any(e["source"]["rel_path"].startswith(f"{file}/")
                    for file in failed))
    result.failed.sort(key=lambda f: f["file"])
    result.skipped.sort(key=lambda f: f["file"])

    if not dry_run and (opened or not store.index_path.is_file()):
        store.save_index(list(by_id.values()))
    return result


def _report_problem(result: SyncResult, source_file: SourceFile,
                    outcome: dict) -> None:
    if outcome["status"] == "not_activity":
        result.skipped.append({"file": source_file.rel_path,
                               "reason": "not_activity"})
    else:
        result.failed.append({"file": source_file.rel_path,
                              "error": outcome["error"]})

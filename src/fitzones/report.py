"""Text output for list, show and doctor, and the checks behind doctor."""

from __future__ import annotations

import re
from pathlib import Path

from fitzones.config import UsageError
from fitzones.metrics import FLAGS
from fitzones.schema import have_jsonschema, validation_errors
from fitzones.store import Store, entry_from_document

DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def duration_text(value) -> str:
    """Seconds as h:mm:ss."""
    if value is None:
        return "-"
    total = int(round(value))
    return f"{total // 3600}:{total % 3600 // 60:02d}:{total % 60:02d}"


def _cell(value, suffix: str = "") -> str:
    return "-" if value is None else f"{value}{suffix}"


def local_date(entry: dict) -> str:
    return (entry.get("start_time_local") or entry["start_time_utc"])[:10]


def check_date(value: str | None, flag: str) -> str | None:
    if value is not None and not DATE.match(value):
        raise UsageError(f"{flag} needs a date as YYYY-MM-DD, got {value!r}")
    return value


# --- list ----------------------------------------------------------------

def filter_entries(
    entries: list[dict], *, sport=None, sub_sport=None, since=None,
    until=None, has_power=False, has_hr=False, limit=None,
) -> list[dict]:
    check_date(since, "--since")
    check_date(until, "--until")
    if limit is not None and limit < 1:
        raise UsageError("--limit must be at least 1")
    out = []
    for entry in entries:
        day = local_date(entry)
        if sport and entry.get("sport") != sport:
            continue
        if sub_sport and entry.get("sub_sport") != sub_sport:
            continue
        if since and day < since:
            continue
        if until and day > until:
            continue
        if has_power and not entry.get("has_power"):
            continue
        if has_hr and not entry.get("has_hr"):
            continue
        out.append(entry)
    if limit is not None:
        out = out[-limit:]
    return out


def table(rows: list[list[str]], right: set[int] = frozenset()) -> str:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = []
    for row in rows:
        cells = [cell.rjust(width) if i in right else cell.ljust(width)
                 for i, (cell, width) in enumerate(zip(row, widths))]
        lines.append("  ".join(cells).rstrip())
    return "\n".join(lines)


def list_text(entries: list[dict]) -> str:
    if not entries:
        return "no activities"
    rows = [["date", "time", "sport", "duration", "km", "hr", "W", "id",
             "flags"]]
    for entry in entries:
        start = entry.get("start_time_local") or entry["start_time_utc"]
        sport = entry.get("sub_sport") or entry.get("sport") or "-"
        if entry.get("sub_sport") in (None, "generic"):
            sport = entry.get("sport") or "-"
        distance = entry.get("distance_m")
        rows.append([
            start[:10], start[11:16], sport,
            duration_text(entry.get("timer_time_s")),
            "-" if distance is None else f"{distance / 1000:.1f}",
            _cell(entry.get("avg_hr")), _cell(entry.get("avg_power_w")),
            entry["id"], ",".join(entry.get("flags") or []),
        ])
    return table(rows, right={3, 4, 5, 6})


# --- show ----------------------------------------------------------------

def resolve_id(entries: list[dict], wanted: str) -> dict:
    """The entry with this id, or with this unique id prefix."""
    for entry in entries:
        if entry["id"] == wanted:
            return entry
    matches = [e for e in entries if e["id"].startswith(wanted)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise UsageError(f"no activity with the id {wanted!r}")
    shown = ", ".join(e["id"] for e in matches[:5])
    more = f" and {len(matches) - 5} more" if len(matches) > 5 else ""
    raise UsageError(f"{wanted!r} matches several activities: {shown}{more}")


def zone_lines(times: list | None, bounds: list | None, unit: str) -> list[str]:
    """Garmin's own time in zones: slot k lies between bound k-1 and bound k."""
    if not times:
        return []
    bounds = [b for b in (bounds or []) if b is not None]
    slots = list(times)
    while len(slots) > 1 and not slots[-1] and len(slots) > len(bounds) + 1:
        slots.pop()
    lines = []
    for k, value in enumerate(slots):
        low = bounds[k - 1] if 0 < k <= len(bounds) else None
        high = bounds[k] if k < len(bounds) else None
        if low is None and high is not None:
            label = f"below {high}"
        elif low is not None and high is not None:
            label = f"{low}-{max(low, high - 1)}"
        elif low is not None:
            label = f"{low} and above"
        else:
            label = f"slot {k}"
        lines.append(f"    {label + ' ' + unit:<20}{duration_text(value):>9}")
    return lines


def show_text(document: dict) -> str:
    activity = document["activity"]
    devices = document["devices"]
    summary = document["summary"]
    device_summary = document["device_summary"]
    settings = document["device_settings"]
    start = activity["start_time_local"] or activity["start_time_utc"]
    sport = activity["sport"] or "-"
    if activity["sub_sport"] not in (None, "generic"):
        sport += f" ({activity['sub_sport']})"
    distance = activity["distance_m"]

    lines = [
        document["id"],
        f"  start      {start[:10]} {start[11:19]}",
        f"  sport      {sport}",
        f"  recorder   {devices['recorder']['product'] or '-'}",
        f"  duration   {duration_text(activity['timer_time_s'])} timer, "
        f"{duration_text(activity['elapsed_time_s'])} elapsed, "
        f"{duration_text(activity['moving_time_s'])} moving",
        "  distance   "
        + ("-" if distance is None else f"{distance / 1000:.2f} km")
        + f", {_cell(activity['ascent_m'], ' m')} up",
    ]
    hr = summary["hr"]
    if hr:
        source = devices["heart_rate"]["source"] if devices["heart_rate"] else "-"
        lines.append(f"  heart rate avg {hr['avg']}, max {hr['max']} ({source})")
    power = summary["power"]
    if power:
        meter = devices["power"]["product"] if devices["power"] else None
        lines.append(
            f"  power      avg {power['avg_w']} W, normalized "
            f"{_cell(power['normalized_w'], ' W')}, max {power['max_w']} W, "
            f"{power['work_kj']} kJ ({meter or '-'})")
    cadence = summary["cadence"]
    if cadence:
        lines.append(f"  cadence    avg {cadence['avg_rpm']}, "
                     f"max {cadence['max_rpm']}")

    hr_zones = zone_lines(device_summary["time_in_hr_zone_s"],
                          settings["hr_zone_bounds"], "bpm")
    if hr_zones:
        lines += ["  time in heart rate zones (device)"] + hr_zones
    power_zones = zone_lines(device_summary["time_in_power_zone_s"],
                             settings["power_zone_bounds"], "W")
    if power_zones:
        lines += ["  time in power zones (device, FTP "
                  f"{_cell(settings['ftp_w'], ' W')})"] + power_zones

    best = document["best_efforts"]
    if best["power_w"] or best["hr"]:
        lines.append("  best efforts")
        for i, duration in enumerate(best["durations_s"]):
            watts = best["power_w"][i] if best["power_w"] else None
            bpm = best["hr"][i] if best["hr"] else None
            if watts is None and bpm is None:
                continue
            lines.append(
                f"    {duration_text(duration):>8}  "
                f"{_cell(watts, ' W'):>7}  {_cell(bpm, ' bpm'):>8}")
    lines.append("  flags      " + (", ".join(document["flags"]) or "none"))
    return "\n".join(lines)


# --- doctor --------------------------------------------------------------

def doctor(store: Store, *, source_rel_paths: set[str] | None = None,
           rebuild_index: bool = False) -> dict:
    """Check every activity file and the index against each other."""
    report = {
        "validator": "jsonschema" if have_jsonschema() else "structural",
        "checked": 0,
        "index_ok": True,
        "index_rebuilt": False,
        "invalid": [],
        "missing_files": [],
        "unindexed_files": [],
        "hash_mismatch": [],
        "orphans": None,
        "flags": {},
        "ok": True,
    }
    if rebuild_index:
        entries, _ = store.rebuild_entries()
        store.save_index(entries)
        report["index_rebuilt"] = True
    else:
        entries = store.read_index_file()
        if entries is None:
            report["index_ok"] = False
            entries = []

    by_path = {entry["path"]: entry for entry in entries}
    seen = set()
    for path in store.activity_files():
        rel = path.relative_to(store.out).as_posix()
        seen.add(rel)
        report["checked"] += 1
        try:
            document = store.read_document({"path": rel})
        except (OSError, ValueError) as exc:
            report["invalid"].append({"file": rel, "errors": [
                f"cannot be read as JSON: {exc}"]})
            continue
        errors = validation_errors(document)
        if errors:
            report["invalid"].append({"file": rel, "errors": errors[:10]})
            continue
        entry = by_path.get(rel)
        if entry is None:
            report["unindexed_files"].append(rel)
        elif (entry["source"]["sha256"] != document["source"]["sha256"]
              or entry["id"] != document["id"]
              or entry_from_document(document)["path"] != rel):
            report["hash_mismatch"].append(entry["id"])
    report["missing_files"] = sorted(
        entry["id"] for path, entry in by_path.items() if path not in seen)

    if source_rel_paths is not None:
        report["orphans"] = sorted(
            entry["id"] for entry in entries
            if entry["source"]["rel_path"] not in source_rel_paths)

    counts = {flag: 0 for flag in FLAGS}
    for entry in entries:
        for flag in entry.get("flags") or []:
            counts[flag] = counts.get(flag, 0) + 1
    report["flags"] = {flag: n for flag, n in counts.items() if n}
    report["ok"] = (report["index_ok"] and not report["invalid"]
                    and not report["missing_files"]
                    and not report["unindexed_files"]
                    and not report["hash_mismatch"])
    return report


def doctor_text(report: dict) -> str:
    lines = [f"checked {report['checked']} activity files "
             f"({report['validator']} validation)"]
    if report["index_rebuilt"]:
        lines.append("index.json rebuilt from the activity files")
    if not report["index_ok"]:
        lines.append("index.json is missing or unreadable "
                     "(run doctor --rebuild-index or sync)")
    for item in report["invalid"]:
        lines.append(f"invalid   {item['file']}")
        lines += [f"            {error}" for error in item["errors"]]
    for activity in report["missing_files"]:
        lines.append(f"missing   {activity} (in the index, file is gone)")
    for path in report["unindexed_files"]:
        lines.append(f"unindexed {path} (file without index entry)")
    for activity in report["hash_mismatch"]:
        lines.append(f"mismatch  {activity} (index and file disagree)")
    if report["orphans"] is not None:
        for activity in report["orphans"]:
            lines.append(f"orphan    {activity} (source file is gone, kept)")
    if report["flags"]:
        lines.append("flags:")
        lines += [f"  {flag:<24}{count:>6}"
                  for flag, count in report["flags"].items()]
    lines.append("everything is consistent" if report["ok"]
                 else "problems found")
    return "\n".join(lines)

"""Command line interface: argument parsing, command dispatch, exit codes."""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

from fitzones import COMPUTE_VERSION, SCHEMA_VERSION, __version__
from fitzones.config import (
    Settings,
    UsageError,
    check_out_is_outside_source,
    load_settings,
)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


def version_text() -> str:
    return (
        f"fitzones {__version__} "
        f"(schema {SCHEMA_VERSION}, compute {COMPUTE_VERSION})"
    )


def info(args, text: str) -> None:
    """Progress and warnings go to standard error."""
    if not getattr(args, "quiet", False):
        print(text, file=sys.stderr)


def print_json(value) -> None:
    json.dump(value, sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")


def settings_from(args) -> Settings:
    return load_settings(
        source=getattr(args, "source", None),
        out=args.out,
        jobs=getattr(args, "jobs", None),
        config=args.config,
    )


# --- sync ----------------------------------------------------------------

def cmd_sync(args) -> int:
    from fitzones.sync import sync

    settings = settings_from(args)
    if settings.source is None:
        raise UsageError(
            "no source folder: give --source DIR, set FITZONES_SOURCE "
            "or put source into fitzones.toml")
    if not settings.source.is_dir():
        raise UsageError(f"source folder not found: {settings.source}")
    check_out_is_outside_source(settings.source, settings.out)

    def progress(done: int, total: int) -> None:
        if done == total or done % 50 == 0:
            info(args, f"converted {done} of {total}")

    result = sync(settings.source, settings.out, jobs=settings.jobs,
                  force=args.force, dry_run=args.dry_run, progress=progress)

    if args.as_json:
        print_json(result.as_dict())
    else:
        would = "would be " if args.dry_run else ""
        for activity in result.added:
            print(f"{would}added    {activity}")
        for activity in result.updated:
            print(f"{would}updated  {activity}")
        for item in result.skipped:
            print(f"skipped  {item['file']} ({item['reason']})")
        for item in result.failed:
            print(f"failed   {item['file']}: {item['error']}")
        for activity in result.orphans:
            print(f"orphan   {activity} (source file is gone, kept)")
        print(f"{len(result.added)} added, {len(result.updated)} updated, "
              f"{result.unchanged} unchanged, {len(result.skipped)} skipped, "
              f"{len(result.failed)} failed, {len(result.orphans)} orphans"
              + (" (dry run, nothing written)" if args.dry_run else ""))
    return EXIT_FAILED if result.failed else EXIT_OK


# --- list, show, doctor --------------------------------------------------

def cmd_list(args) -> int:
    from fitzones import report
    from fitzones.store import Store

    settings = settings_from(args)
    entries = report.filter_entries(
        Store(settings.out).load_entries(),
        sport=args.sport, sub_sport=args.sub_sport, since=args.since,
        until=args.until, has_power=args.has_power, has_hr=args.has_hr,
        limit=args.limit)
    if args.as_json:
        print_json(entries)
    else:
        print(report.list_text(entries))
    return EXIT_OK


def cmd_show(args) -> int:
    from fitzones import report
    from fitzones.store import Store

    settings = settings_from(args)
    store = Store(settings.out)
    entry = report.resolve_id(store.load_entries(), args.id)
    try:
        document = store.read_document(entry)
    except (OSError, ValueError) as exc:
        print(f"fitzones: cannot read {entry['path']}: {exc}", file=sys.stderr)
        return EXIT_FAILED
    if args.as_json:
        if not args.series:
            document = {k: v for k, v in document.items() if k != "series"}
        print_json(document)
    else:
        print(report.show_text(document))
    return EXIT_OK


def cmd_doctor(args) -> int:
    from fitzones import report
    from fitzones.store import Store
    from fitzones.sync import scan_source

    settings = settings_from(args)
    source_paths = None
    if settings.source is not None and settings.source.is_dir():
        files, _, _ = scan_source(settings.source)
        source_paths = {f.rel_path for f in files}
    result = report.doctor(Store(settings.out), source_rel_paths=source_paths,
                           rebuild_index=args.rebuild_index)
    if args.as_json:
        print_json(result)
    else:
        print(report.doctor_text(result))
    return EXIT_OK if result["ok"] else EXIT_FAILED


# --- export --------------------------------------------------------------

def cmd_export(args) -> int:
    from fitzones import report
    from fitzones.export import csv_text
    from fitzones.jsonio import write_text_atomic
    from fitzones.store import EXPORT_DIR, Store
    from fitzones.zones import load_zones_file

    settings = settings_from(args)
    zones = load_zones_file(Path(args.zones)) if args.zones else None
    store = Store(settings.out)
    entries = report.filter_entries(
        store.load_entries(), sport=args.sport, since=args.since,
        until=args.until)

    failed = []

    def documents():
        for entry in entries:
            try:
                yield store.read_document(entry)
            except (OSError, ValueError) as exc:
                failed.append(entry["id"])
                print(f"fitzones: cannot read {entry['path']}: {exc}",
                      file=sys.stderr)

    text = csv_text(documents(), zones)
    rows = len(entries) - len(failed)
    if args.output == "-":
        sys.stdout.write(text)
    else:
        target = (Path(args.output) if args.output
                  else settings.out / EXPORT_DIR / "activities.csv")
        write_text_atomic(target, text)
        info(args, f"wrote {rows} rows to {target}")
    return EXIT_FAILED if failed else EXIT_OK


# --- convert -------------------------------------------------------------

def cmd_convert(args) -> int:
    from fitzones.document import convert_bytes
    from fitzones.fitreader import FitReadError, NotAnActivity
    from fitzones.jsonio import dumps_document, write_text_atomic
    from fitzones.sync import fit_members

    path = Path(args.file)
    name = path.name
    try:
        if path.suffix.lower() == ".zip":
            members = fit_members(path)
            if len(members) != 1:
                print(f"fitzones: {path}: {len(members)} FIT files in the "
                      "archive, convert needs exactly one (use sync)",
                      file=sys.stderr)
                return EXIT_FAILED
            name = f"{name}/{members[0].filename}"
            with zipfile.ZipFile(path) as archive:
                data = archive.read(members[0])
        else:
            data = path.read_bytes()
    except Exception as exc:  # damaged archives raise many types
        reason = getattr(exc, "strerror", None) or exc
        print(f"fitzones: cannot read {path}: {reason}", file=sys.stderr)
        return EXIT_FAILED
    try:
        document = convert_bytes(data, name)
    except NotAnActivity as exc:
        print(f"fitzones: {path}: not an activity file ({exc})",
              file=sys.stderr)
        return EXIT_FAILED
    except FitReadError as exc:
        print(f"fitzones: {path}: cannot be read as FIT ({exc})",
              file=sys.stderr)
        return EXIT_FAILED
    text = dumps_document(document)
    if args.output and args.output != "-":
        write_text_atomic(Path(args.output), text)
        info(args, f"wrote {args.output}")
    else:
        sys.stdout.write(text)
    return EXIT_OK


# --- schema --------------------------------------------------------------

def cmd_schema(args) -> int:
    from fitzones.schema import schema_text

    sys.stdout.write(schema_text())
    return EXIT_OK


# --- parser --------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", metavar="DIR", help="output directory")
    common.add_argument("--config", metavar="FILE", help="configuration file")
    common.add_argument("--quiet", action="store_true",
                        help="no progress on standard error")
    json_option = argparse.ArgumentParser(add_help=False)
    json_option.add_argument("--json", action="store_true", dest="as_json",
                             help="print one JSON value on standard output")

    parser = argparse.ArgumentParser(
        prog="fitzones",
        description="Turn Garmin FIT activity files into one JSON file per "
                    "activity.",
    )
    parser.add_argument("--version", action="version", version=version_text())
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("sync", parents=[common, json_option],
                       help="convert new or changed FIT files of a folder, "
                            "zipped or not")
    p.add_argument("--source", metavar="DIR", help="folder with .fit and .zip files")
    p.add_argument("--force", action="store_true",
                   help="convert every file again")
    p.add_argument("--jobs", type=int, metavar="N",
                   help="parallel conversions (default: number of CPUs)")
    p.add_argument("--dry-run", action="store_true",
                   help="report what would happen, write nothing")
    p.set_defaults(handler=cmd_sync)

    p = sub.add_parser("list", parents=[common, json_option],
                       help="list converted activities")
    p.add_argument("--sport")
    p.add_argument("--sub-sport")
    p.add_argument("--since", metavar="DATE", help="local date, YYYY-MM-DD")
    p.add_argument("--until", metavar="DATE", help="local date, YYYY-MM-DD")
    p.add_argument("--has-power", action="store_true")
    p.add_argument("--has-hr", action="store_true")
    p.add_argument("--limit", type=int, metavar="N",
                   help="only the N most recent")
    p.set_defaults(handler=cmd_list)

    p = sub.add_parser("show", parents=[common, json_option],
                       help="show one activity")
    p.add_argument("id", metavar="ID", help="an id or a unique beginning of one")
    p.add_argument("--series", action="store_true",
                   help="with --json: include the time series")
    p.set_defaults(handler=cmd_show)

    p = sub.add_parser("doctor", parents=[common, json_option],
                       help="validate the output and report data quality")
    p.add_argument("--source", metavar="DIR",
                   help="folder with FIT files, to find orphans")
    p.add_argument("--rebuild-index", action="store_true",
                   help="rebuild index.json from the activity files")
    p.set_defaults(handler=cmd_doctor)

    p = sub.add_parser("export", parents=[common],
                       help="export all activities as CSV")
    p.add_argument("format", choices=["csv"])
    p.add_argument("-o", "--output", metavar="FILE",
                   help="target file, - for standard output "
                        "(default: <out>/export/activities.csv)")
    p.add_argument("--zones", metavar="FILE",
                   help="zones file; default are the device zones of each file")
    p.add_argument("--sport")
    p.add_argument("--since", metavar="DATE", help="local date, YYYY-MM-DD")
    p.add_argument("--until", metavar="DATE", help="local date, YYYY-MM-DD")
    p.set_defaults(handler=cmd_export)

    p = sub.add_parser("convert", parents=[common, json_option],
                       help="convert one FIT file, or a zip with one, to JSON")
    p.add_argument("file", metavar="FILE",
                   help="a .fit file, or a .zip archive with one inside")
    p.add_argument("-o", "--output", metavar="FILE.json",
                   help="write here instead of standard output")
    p.set_defaults(handler=cmd_convert)

    p = sub.add_parser("schema", parents=[common, json_option],
                       help="print the JSON Schema of the activity document")
    p.set_defaults(handler=cmd_schema)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse exits with 2 on wrong usage
        return int(exc.code or 0)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_usage(sys.stderr)
        return EXIT_USAGE
    try:
        return handler(args)
    except UsageError as exc:
        print(f"fitzones: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except BrokenPipeError:
        return EXIT_OK

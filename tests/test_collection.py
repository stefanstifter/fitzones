"""Regression run on a full collection of real FIT files. Local only.

    FITZONES_TEST_SOURCE=/path/to/fit-files pytest -m collection -s

Optional: FITZONES_TEST_OUT keeps the converted files between runs,
FITZONES_TEST_REPORT names a text file for the list of deviating activities.
Nothing from such a run belongs in the repository.
"""

from __future__ import annotations

import json
import os
import time
from multiprocessing import Pool
from pathlib import Path

import pytest

from fitzones.schema import validation_errors
from fitzones.store import Store
from fitzones.sync import read_source, scan_source, sync
from fitzones.zones import time_in_zones

pytestmark = pytest.mark.collection

SOURCE = os.environ.get("FITZONES_TEST_SOURCE")
JOBS = os.cpu_count() or 1

ZONE_TOLERANCE_S = 60
ZONE_TOLERANCE_FRACTION = 0.03
ZONE_MIN_SHARE = 0.95
NP_TOLERANCE_W = 5
NP_MIN_SHARE = 0.90


def report(lines: list[str]) -> None:
    text = "\n".join(lines)
    print("\n" + text)
    target = os.environ.get("FITZONES_TEST_REPORT")
    if target:
        with open(target, "a", encoding="utf-8") as file:
            file.write(text + "\n\n")


@pytest.fixture(scope="module")
def collection(tmp_path_factory):
    if not SOURCE:
        pytest.skip("FITZONES_TEST_SOURCE is not set")
    source = Path(SOURCE)
    out = Path(os.environ.get("FITZONES_TEST_OUT")
               or tmp_path_factory.mktemp("collection"))
    result = sync(source, out, jobs=JOBS)
    return source, out, result


@pytest.fixture(scope="module")
def documents(collection):
    _, out, _ = collection
    return [json.loads(path.read_text())
            for path in Store(out).activity_files()]


def _validate(path: str) -> tuple[str, list[str]]:
    return path, validation_errors(json.loads(Path(path).read_text()))


def _decode_with_fitdecode(source_file) -> tuple[str, tuple]:
    import io

    import fitdecode

    by_second = {}
    with fitdecode.FitReader(io.BytesIO(read_source(source_file))) as reader:
        for frame in reader:
            if (isinstance(frame, fitdecode.FitDataMessage)
                    and frame.name == "record"):
                t = frame.get_value("timestamp", fallback=None)
                if t is None:
                    continue
                by_second[t.replace(microsecond=0)] = (
                    frame.get_value("heart_rate", fallback=None),
                    frame.get_value("power", fallback=None))
    hr = [v[0] for v in by_second.values() if v[0] is not None]
    power = [v[1] for v in by_second.values() if v[1] is not None]
    return source_file.rel_path, (len(by_second), sum(hr), sum(power))


def test_every_file_converts(collection):
    source, _, result = collection
    files, _, empty = scan_source(source)
    assert result.failed == []
    assert len(files) + len(empty) == (len(result.added) + len(result.updated)
                          + result.unchanged + len(result.skipped))


def test_second_sync_is_quick_and_writes_nothing(collection):
    source, out, _ = collection
    started = time.monotonic()
    result = sync(source, out, jobs=JOBS)
    assert time.monotonic() - started < 5
    assert result.written == []


def test_every_document_validates(collection):
    _, out, _ = collection
    paths = [str(path) for path in Store(out).activity_files()]
    with Pool(JOBS) as pool:
        invalid = [(path, errors) for path, errors
                   in pool.imap_unordered(_validate, paths, chunksize=8)
                   if errors]
    assert invalid == []


def test_records_agree_with_fitdecode(collection, documents):
    source, _, _ = collection
    ours = {}
    for document in documents:
        series = document["series"]
        ours[document["source"]["file"]] = (
            len(series["t_s"]),
            sum(v for v in series.get("hr", []) if v is not None),
            sum(v for v in series.get("power_w", []) if v is not None),
        )
    files = [f for f in scan_source(source)[0] if f.rel_path in ours]
    with Pool(JOBS) as pool:
        theirs = dict(pool.imap_unordered(_decode_with_fitdecode, files,
                                          chunksize=8))
    different = {rel: (ours[rel], theirs[rel]) for rel in theirs
                 if ours[rel] != theirs[rel]}
    assert different == {}


def test_time_in_zones_matches_garmin(documents):
    """Zones from our histogram with the device's own boundaries against the
    time in zones the device stored itself."""
    compared, deviating = 0, []
    per_metric = {"hr": [0, 0], "power": [0, 0]}
    for document in documents:
        timer = document["activity"]["timer_time_s"] or 0
        tolerance = max(ZONE_TOLERANCE_S, ZONE_TOLERANCE_FRACTION * timer)
        worst = {}
        for metric, times_key, bounds_key in (
                ("hr", "time_in_hr_zone_s", "hr_zone_bounds"),
                ("power", "time_in_power_zone_s", "power_zone_bounds")):
            garmin = document["device_summary"][times_key]
            bounds = document["device_settings"][bounds_key]
            histogram = document["histograms"][metric]
            if not garmin or not bounds or histogram is None or not sum(garmin):
                continue
            bounds = [b for b in bounds if b is not None]
            mine = time_in_zones(histogram, bounds)
            size = max(len(mine), len(garmin))
            mine = mine + [0] * (size - len(mine))
            garmin = list(garmin) + [0] * (size - len(garmin))
            worst[metric] = max(abs(a - b) for a, b in zip(mine, garmin))
            per_metric[metric][0] += 1
            if worst[metric] > tolerance:
                per_metric[metric][1] += 1
        if not worst:
            continue
        compared += 1
        if max(worst.values()) > tolerance:
            deviating.append(
                f"  {document['id']}: "
                + ", ".join(f"{m} off by {round(d)} s"
                            for m, d in worst.items() if d > tolerance)
                + f" (tolerance {round(tolerance)} s)")
    share = 1 - len(deviating) / compared
    report([
        f"time in zones: {compared} files with Garmin's own numbers, "
        f"{len(deviating)} deviate, {share:.1%} within tolerance",
        *[f"  {metric}: {n - bad} of {n} within tolerance ({1 - bad / n:.1%})"
          for metric, (n, bad) in per_metric.items() if n],
        *deviating,
    ])
    assert share >= ZONE_MIN_SHARE


def test_normalized_power_matches_garmin(documents):
    compared, deviating = 0, []
    for document in documents:
        power = document["summary"]["power"]
        garmin = document["device_summary"]["normalized_power_w"]
        if not power or power["normalized_w"] is None or not garmin:
            continue
        compared += 1
        if abs(power["normalized_w"] - garmin) > NP_TOLERANCE_W:
            deviating.append(
                f"  {document['id']}: {power['normalized_w']} W, "
                f"Garmin {garmin} W, flags {document['flags']}")
    share = 1 - len(deviating) / compared
    report([
        f"normalized power: {compared} files, {len(deviating)} differ by "
        f"more than {NP_TOLERANCE_W} W, {share:.1%} within tolerance",
        *deviating,
    ])
    assert share >= NP_MIN_SHARE

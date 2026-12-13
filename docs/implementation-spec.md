# How fitzones 2.1.0 works

This document describes the behaviour of fitzones 2.1.0: what it reads, how it computes, what it writes, and why it is built that way. The README explains how to use it. When a change to the code alters something described here, this document changes with it.

## 1. Scope

- Reads Garmin activity FIT files from any folder (also inside `.zip` archives), read-only.
- Writes one JSON document per activity, described by a published JSON Schema.
- Keeps an index of all converted activities and converts only new or changed files.
- Commands: `sync`, `convert`, `list`, `show`, `export csv`, `doctor`, `schema`.
- Exports a CSV with time in heart rate and power zones, from device zones or a zones file.

**Not included**

- No HTML, no upload, no stored personal thresholds.
- No GPX or TCX input, no FIT writing outside the tests.
- No heart rate variability: the R-R intervals in `hrv` messages are ignored.
- Multisport files: only the first session is described, with the flag `multiple_sessions`.

## 2. Repository layout

```
pyproject.toml
README.md
CHANGELOG.md
LICENSE
docs/implementation-spec.md
src/fitzones/
  __init__.py          version constants
  __main__.py          python -m fitzones
  cli.py               argument parsing, command dispatch, exit codes
  config.py            settings from flags, environment, fitzones.toml
  fitreader.py         FIT bytes -> ParsedActivity (only module importing the SDK)
  model.py             dataclasses shared by the modules
  timeline.py          timer intervals, pauses, sample durations, 1 Hz stream
  metrics.py           histograms, normalized power, best efforts, summary, flags
  ids.py               activity type and id
  document.py          ParsedActivity + Metrics -> JSON document (dict)
  jsonio.py            deterministic writer, atomic write, reader
  schema.py            loads the schema, validates documents
  schema/activity.schema.json
  store.py             output directory, index.json
  sync.py              source scan, change detection, parallel conversion, orphans
  zones.py             zones file, device zones, histogram -> time in zones
  export.py            CSV export
  report.py            text output for list and show, checks behind doctor
tests/
  fitbuilder.py        builds small synthetic FIT files with the SDK's encoder
  helpers.py           builds parsed activities without a file
  conftest.py
  test_*.py
```

## 3. Tooling

- Python `>=3.12`. Build backend: `hatchling`. Entry point: `fitzones = fitzones.cli:main`.
- Runtime dependency: `garmin-fit-sdk>=21.223,<22`. Nothing else; all number work uses the standard library.
- Development dependencies (extra `dev`): `pytest`, `jsonschema`, `fitdecode`.
- `jsonschema` is optional at runtime. `doctor` uses it when installed and otherwise falls back to a structural check (required keys and types of the top level), and says which one ran.

## 4. Version constants

In `fitzones/__init__.py`:

| Constant | Value | Changes when |
|---|---|---|
| `__version__` | `"2.1.0"` | every release |
| `SCHEMA_VERSION` | `1` | a field is renamed, removed or changes meaning; adding a field does not change it |
| `COMPUTE_VERSION` | `1` | any computed number could change for the same FIT file |

`sync` converts a file again when its stored `schema_version` or `compute_version` differs from the constants.

## 5. Data flow

The modules pass frozen dataclasses (`model.py`) to each other. Times are timezone-aware UTC `datetime`; `None` means "not in the file".

| Step | Input | Output |
|---|---|---|
| `fitreader.read_activity` | bytes of a FIT file | `ParsedActivity`: session, devices, device settings and summary, `Record`s, `Lap`s, `TimerEvent`s |
| `timeline.build_timeline` | records, timer events | `Timeline`: active intervals, pauses, a duration per record, the 1 Hz stream |
| `metrics.compute_metrics` | `ParsedActivity`, `Timeline` | `Metrics`: summary, best efforts, histograms, moving time, flags |
| `document.build_document` | all of the above | the JSON document as a `dict` |

`document.convert_bytes` runs all four steps; `convert` and `sync` both use it.

## 6. Computation rules

Constants live at the top of `timeline.py` and `metrics.py` and are part of `COMPUTE_VERSION`.

### 6.1 Reading (`fitreader.py`)

- `read_activity(data: bytes) -> ParsedActivity`. Raises `NotAnActivity` when `file_id.type` is not `activity` or there is no session or no record, and `FitReadError` when the SDK raises or reports errors.
- Integrity: `Decoder.check_integrity()` on a fresh stream; the result goes to `checksum_ok`. A failed check does not stop the read.
- Decoder options: scale and offset applied, sub-fields and components expanded, types as strings, datetimes as dates, heart rates merged.
- Record mapping: `heart_rate`, `power`, `cadence`, `enhanced_speed` (fallback `speed`), `enhanced_altitude` (fallback `altitude`), `distance`, `position_lat`/`position_long` converted from semicircles to degrees (`value * 180 / 2**31`), `temperature`, `enhanced_respiration_rate`.
- `balance_right_pct`: record field `left_right_balance`; when bit 7 is set the low 7 bits are the right leg's share in percent, otherwise `None`.
- `start`: `session.start_time`, fallback first record.
- `utc_offset_s`: `activity.local_timestamp` (seconds since the FIT epoch, local wall clock) minus the FIT-epoch seconds of `activity.timestamp`, rounded to the nearest 900 s. `None` when either is missing.
- Timer events: `event == "timer"`; `event_type == "start"` is running, every type starting with `stop` is not.
- Sensors: `device_info` messages whose `source_type` is not `local`, de-duplicated by (type, manufacturer, product, serial number), type taken from `antplus_device_type`, `ble_device_type` or `device_type`. A message without `source_type` counts as local.
- `has_wrist_hr`: a local `device_info` with the local device type `whr` exists.

### 6.2 Timeline (`timeline.py`)

- **Active intervals**: built from the timer events in order. A start opens an interval, a stop closes it. An interval still open at the end closes at the last record. Without any timer event there is one interval from first to last record.
- **Pauses**: the gaps between consecutive active intervals.
- **Sample duration**: record `i` stands for the time since record `i-1`: `d_i = length of (t_{i-1}, t_i] ∩ active`. The first record gets 0.
- **Gaps**: if `d_i > MAX_GAP_S` (120 s), the record gets 0 and `d_i` is added to `gap_s`. Watches with sparse recording legitimately step 10 to 60 s and Garmin counts that time, so a limit of 10 s would throw real data away.
- **1 Hz stream**: one entry per whole active second in time order, pauses removed. Each entry is the index of the record that covers that second, or `None` inside a gap. Used for normalized power, best efforts and the half split.

### 6.3 Valid values

- Heart rate outside 30 to 230 bpm and power outside 0 to 2,500 W count as missing in every computation and stay unchanged in `series`. Such heart rates raise the flag `hr_out_of_range`, power above the limit raises `power_spikes`.

### 6.4 Histograms

- `hr`: seconds per bpm, a dense array from the lowest to the highest bpm that occurred. Weight of a record is its sample duration.
- `power`: seconds per watt, dense from 0 W to the highest value, `bin_w` fixed at 1.
- `basis` is always `"timer_time"`.
- A metric with no valid value at all gets `null` instead of an object.

### 6.5 Summary numbers

All averages are weighted by sample duration over records with a valid value.

| Field | Rule |
|---|---|
| `coverage.hr_fraction`, `power_fraction`, `gps_fraction` | duration with a valid value divided by total sample duration |
| `coverage.timed_s`, `coverage.gap_s` | total sample duration; total gap time |
| `hr.avg`, `hr.max` | rounded to whole bpm |
| `power.avg_w`, `power.max_w` | zeros included in the average |
| `power.normalized_w` | on the 1 Hz stream, missing counted as 0 W: 30 s rolling mean, mean of the 4th powers, 4th root. `null` below 300 s of stream |
| `power.work_kj` | sum of power × duration / 1000 |
| `power.coasting_s` | duration at exactly 0 W |
| `power.balance_right_pct` | power-weighted mean of `balance_right_pct`, one decimal; `null` without data |
| `cadence.avg_rpm`, `max_rpm` | average over records with cadence above 0 |
| `speed.avg_moving_kmh`, `max_kmh` | average over moving records |
| `temperature.avg_c`, `min_c`, `max_c` | average with one decimal |
| `first_half`, `second_half` | the 1 Hz stream cut in the middle; each with `avg_hr`, `avg_w`, `normalized_w` |

- **Moving time**: sum of sample durations where speed is at least 1.33 m/s for sport `cycling` and 0.5 m/s for every other sport. `null` when the file has no speed.

### 6.6 Best efforts

- Durations in seconds: 1, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 5400, 7200, 10800, 14400.
- For each duration the highest mean over any window of that length in the 1 Hz stream, found with a sliding window.
- Power: missing seconds count as 0 W. Heart rate: mean over the valid seconds of the window.
- A window with more than 10 % missing seconds is skipped.
- Durations longer than the stream, or without any valid window, give `null`.
- Values are rounded to whole watts and whole bpm.

### 6.7 Flags

A fixed list; the schema allows only these.

| Flag | Condition |
|---|---|
| `no_hr` | no valid heart rate at all |
| `hr_partial` | heart rate coverage above 0 and below 0.9 |
| `hr_wrist` | heart rate present, no external heart rate sensor, wrist sensor present |
| `power_partial` | power coverage above 0 and below 0.9 |
| `power_spikes` | at least one power value above 2,500 W |
| `hr_out_of_range` | at least one heart rate outside 30 to 230 |
| `no_gps` | GPS coverage below 0.1 and the activity is not indoor |
| `recording_gaps` | `gap_s` above 60 s or above 2 % of timer time |
| `timer_mismatch` | `timed_s + gap_s` differs from the device's timer time by more than 30 s and more than 2 % |
| `timer_exceeds_elapsed` | device timer time is more than 1 s above elapsed time |
| `checksum_failed` | integrity check failed |
| `multiple_sessions` | more than one session in the file |
| `device_settings_missing` | no zone settings in the file |

## 7. The JSON document

### 7.1 Top level, in this order

`schema_version`, `id`, `source`, `activity`, `devices`, `device_settings`, `device_summary`, `summary`, `best_efforts`, `histograms`, `flags`, `laps`, `pauses`, `series`.

### 7.2 `id` and `source`

- `id` (`ids.py`):
  1. An activity that is already in the index keeps its id.
  2. A FIT file whose name without extension has the form `YYYY-MM-DD_HHMM_<type>` (type: lower case letters, digits and `_`) keeps that name as id. For an archive member the member's name counts, not the archive's.
  3. Otherwise the id is `<local date>_<HHMM>_<type>`, built from `activity.start_time_local` (UTC when there is no offset; seconds are cut off) and the type.
  4. If another ride already has the id, `_2`, `_3`, … is appended.
- The type follows Garmin Connect's type keys. A table maps pairs of sport and sub-sport (`cycling`/`mountain` is `mountain_biking`) and a few sports (`snowboarding` is `resort_skiing_snowboarding_ws`). Anything else is named by its sport (`cycling`/`commuting` is `cycling`), or by its sub-sport where the sport is only `generic`, `training` or `fitness_equipment` (`training`/`yoga` is `yoga`). Without any of them it is `other`.
- `source`: `file` (the path relative to the source folder, for archive members `archive.zip/member.fit`; for `convert` without the folder). It names the file the document was written from and is not changed when that file moves; the current path is in the index, `sha256`, `size_bytes`, `checksum_ok`, `generated_at` (UTC, seconds), `generator` (`"fitzones 2.1.0"`), `sdk` (`"garmin-fit-sdk 21.223.0"`), `compute_version`.

### 7.3 `activity`

`sport`, `sub_sport`, `profile_name`, `indoor` (sub-sport is one of `indoor_cycling`, `indoor_running`, `indoor_rowing`, `virtual_activity`, `treadmill`, or GPS coverage is 0), `start_time_utc`, `start_time_local` (with offset, or `null`), `utc_offset_s`, `elapsed_time_s`, `timer_time_s` (both from the device), `moving_time_s`, `distance_m`, `ascent_m`, `descent_m`, `start_position` (`[lat, lon]` of the first record with a position, or `null`).

### 7.4 `devices` and `device_settings`

- `devices.recorder`: `manufacturer`, `product`, `software_version`, `serial_number`.
- `devices.heart_rate`: `null` without heart rate, else `source` (`"strap"`, `"wrist"` or `"unknown"`), `manufacturer`, `product`.
- `devices.power`: `null` without power, else `manufacturer`, `product`, `serial_number`, `dual_sided` (true when any record has a left/right balance).
- `devices.sensors`: every external sensor with `type`, `manufacturer`, `product`, `serial_number`, `software_version`, `connection`.
- `device_settings`: `weight_kg`, `resting_hr`, `max_hr`, `threshold_hr`, `ftp_w`, `hr_zone_bounds`, `power_zone_bounds`. The two bounds arrays are copied from the session's `time_in_zone` message (without one, from the first `time_in_zone` message that has bounds) with trailing empty entries removed; `null` when absent. A value of 0 for a heart rate or the FTP becomes `null`.

### 7.5 `device_summary`

Copied from the session message, `null` when absent: `avg_hr`, `max_hr`, `avg_power_w`, `max_power_w`, `normalized_power_w`, `intensity_factor`, `tss`, `work_kj`, `avg_cadence_rpm`, `max_cadence_rpm`, `calories_kcal`, `avg_temperature_c`, `aerobic_training_effect`, `anaerobic_training_effect`, `balance_right_pct` (session `left_right_balance`: low 14 bits divided by 100 when bit 15 is set), `time_in_hr_zone_s`, `time_in_power_zone_s`.

### 7.6 `summary`, `best_efforts`, `histograms`, `flags`

As computed in section 6.

- `best_efforts`: `durations_s` (always the full list), `power_w` and `hr` (arrays of the same length with `null` entries, or `null` for the whole metric).
- `histograms`: `basis`, `hr` (`first_bpm`, `seconds`) and `power` (`first_w`, `bin_w`, `seconds`).

### 7.7 `laps` and `pauses`

- `laps`: one object per lap with `start_s`, `elapsed_time_s`, `timer_time_s`, `distance_m`, `avg_hr`, `max_hr`, `avg_power_w`, `normalized_power_w`, `avg_cadence_rpm`, `ascent_m`, `descent_m`, `trigger`.
- `pauses`: objects with `start_s` and `end_s`.
- All `_s` offsets count from `start_time_utc`.

### 7.8 `series`

- `fields`: the list of columns present, always starting with `t_s`.
- One array per field, all of equal length, one entry per record: `t_s`, `hr`, `power_w`, `cadence_rpm`, `speed_mps`, `altitude_m`, `distance_m`, `lat`, `lon`, `temperature_c`, `respiration_rate`, `balance_right_pct`.
- A column that is empty for the whole activity is left out.
- Rounding: speed 3 decimals, altitude 1, distance 2, position 6, respiration rate 2.

### 7.9 Number and text rules

- Seconds are written as whole numbers when they are whole, otherwise with at most 3 decimals.
- Missing is `null`, never 0 and never an empty string.
- Times are ISO 8601; UTC times end in `Z`.

### 7.10 The file on disk (`jsonio.py`)

- UTF-8, compact separators, **one top-level member per line**, so the first lines of a file show the summary and `series` is the last line.
- The same FIT file and package version give a byte-identical file apart from `generated_at`.
- Written to a temporary file in the target folder, flushed, then renamed over the target.

### 7.11 The schema file

- `src/fitzones/schema/activity.schema.json`, JSON Schema draft 2020-12, shipped inside the package.
- `$id` ends in `activity-1.schema.json`; `schema_version` is `const: 1`.
- `additionalProperties: false` on the top level and on every fixed object; every member listed in 7.1 is required.
- `flags` items are an `enum` of the list in 6.7.
- Consumers of other versions must ignore members they do not know; the schema of a given package version is strict so that typos are caught by the tests.

## 8. Output directory (`store.py`)

```
<out>/activities/<YYYY>/<id>.json
<out>/index.json
<out>/export/activities.csv
```

- `<YYYY>` is the year of `start_time_local`, or of `start_time_utc` when there is no offset.
- `index.json` is both the list of activities and the record of what has been converted:

```json
{
  "index_version": 1,
  "generator": "fitzones 2.1.0",
  "updated_at": "2026-01-02T12:00:00Z",
  "activities": [
    {
      "id": "2026-01-01_1100_gravel_cycling",
      "path": "activities/2026/2026-01-01_1100_gravel_cycling.json",
      "source": {"rel_path": "2026-01-01_1100_gravel_cycling.fit", "size_bytes": 200000,
                 "mtime_ns": 1767268800000000000, "sha256": "…"},
      "schema_version": 1, "compute_version": 1,
      "start_time_utc": "2026-01-01T10:00:00Z", "start_time_local": "2026-01-01T11:00:00+01:00",
      "sport": "cycling", "sub_sport": "gravel_cycling",
      "timer_time_s": 3600, "distance_m": 25000, "ascent_m": 300,
      "avg_hr": 130, "avg_power_w": 180, "normalized_power_w": 190,
      "has_hr": true, "has_power": true, "flags": []
    }
  ]
}
```

- Entries are sorted by `start_time_utc`, then `id`.
- The index is written atomically at the end of every `sync` that had a file to look into, and when it is missing. If it is missing or unreadable, it is rebuilt from the activity files. They do not contain the source file's time, so `mtime_ns` is 0 until the next `sync`.

## 9. Configuration (`config.py`)

- Precedence: command line flag, then environment (`FITZONES_SOURCE`, `FITZONES_OUT`), then `fitzones.toml` in the current folder (or `--config FILE`), then defaults.
- `fitzones.toml` keys: `source`, `out`, `jobs`.
- Defaults: `out = "./data"`, `jobs` = number of CPUs. `source` has no default.
- The package refuses to run (exit 2) when the output folder is the source folder or lies inside it.

## 10. Commands (`cli.py`)

Common rules:

- Results go to standard output, progress and warnings to standard error.
- `--json` makes `sync`, `list`, `show` and `doctor` print exactly one JSON value on standard output and nothing else there. `convert` and `schema` produce JSON anyway and ignore it. `export` does not have it: next to a target format it would read like a JSON export, and `sync` already writes the JSON.
- Exit codes: 0 success, 1 at least one file failed or a check found errors, 2 wrong usage or configuration.
- `--out DIR`, `--config FILE`, `--quiet` work on every command.

### 10.1 `fitzones sync --source DIR [--force] [--jobs N] [--dry-run]`

1. Scan the source folder recursively for `*.fit` (any letter case) and for `*.zip`; every `.fit` member of an archive is a source file named `archive.zip/member.fit`. Members are found in any folder of an archive; other members, `._*` files written by macOS and archives inside archives are ignored. Symbolic links are not followed. Files named like an id come first, then order is by relative path.
2. For each source file decide (section 11): unchanged, new, changed, or needs reconversion.
3. Convert the files that need it in a process pool; each worker returns the document or an error text. The main process settles the ids.
4. Write documents atomically, update the index, find orphans.
5. Report.

Statuses per file: `added`, `updated`, `unchanged`, `skipped` (not an activity file, a duplicate of another file, or an archive without a FIT file), `failed`.

`--json` output:

```json
{
  "source": "/path/to/fit", "out": "/path/to/data",
  "added": ["id", "…"], "updated": [], "unchanged": 100,
  "skipped": [{"file": "x.fit", "reason": "not_activity"}],
  "failed": [{"file": "y.fit", "error": "…"}],
  "orphans": ["id"],
  "written": ["activities/2026/….json"]
}
```

Text output: one line per added, updated, skipped and failed file, then a one-line total. `--dry-run` converts and reports what would happen, but writes nothing. A skipped duplicate also names the activity it duplicates (`duplicate_of`). The reasons are `not_activity`, `duplicate` and `no_fit_file`. An archive that cannot be opened, and a member that is encrypted or damaged, count as `failed`; the other members and files are converted.

### 10.2 `fitzones convert FILE [-o FILE.json]`

Converts one `.fit` file, or the only FIT file in a `.zip` archive, without touching the index. Writes to `-o` or to standard output. Exit 1 with the error on standard error when the file cannot be converted or the archive holds no or several FIT files.

### 10.3 `fitzones list [--sport S] [--sub-sport S] [--since DATE] [--until DATE] [--has-power] [--has-hr] [--limit N]`

Reads only the index. Text: a table with date, sport, duration, distance, average heart rate, average power, flags. `--json`: the matching index entries. Dates are compared against the local start date.

### 10.4 `fitzones show ID [--series]`

`ID` may be a full id or a unique prefix. Text: key numbers, device time in zones with its boundaries, best efforts, flags. `--json`: the document without `series`, or with it when `--series` is given. Unknown or ambiguous id: exit 2. Activity file missing or unreadable: exit 1.

### 10.5 `fitzones export csv [-o FILE] [--zones FILE] [--sport S] [--since DATE] [--until DATE]`

See section 12. Default file: `<out>/export/activities.csv`; `-o -` writes to standard output. The file is rewritten completely on every run. An activity file that cannot be read is named on standard error and left out; the rest is exported and the exit code is 1.

### 10.6 `fitzones doctor [--rebuild-index]`

- Validates every activity file against the schema (see section 3 for the check without `jsonschema`).
- Checks that index and files agree: every entry has a file, every file has an entry, hashes of the stored `source.sha256` match the index.
- Lists orphans (only known when a source is configured) and counts per flag.
- `--rebuild-index` rebuilds `index.json` from the activity files.
- Exit 1 when any file is invalid or index and files disagree.

### 10.7 `fitzones schema`

Prints the schema file. `fitzones --version` prints the package, schema and compute versions.

## 11. Incremental logic (`sync.py`)

A file is known when an index entry has its `source.rel_path`, size and `mtime_ns` (of the archive, for members), the versions are current and the activity file is present. Known files are not opened. Every other file is read and hashed, and the hash decides:

| Situation | Action |
|---|---|
| known file | `unchanged` |
| several files with the same hash | one stands for the ride: the file in the index, else the first in order; the others are `skipped` (`duplicate`) without a conversion |
| hash in the index | `unchanged`; path, size and time in the entry are updated, so a touched, renamed or moved file is known from then on |
| hash in the index, but `schema_version` or `compute_version` old, or activity file missing | convert, `updated` |
| new hash, and the entry of the same path has the same `start_time_utc` or the same id, and its old content is gone | convert, `updated` |
| any other new hash | convert, `added` |
| `--force` | convert everything except duplicates |

- **Ids**: `updated` keeps the id of the entry, `added` takes a free one (section 7.2).
- **Another ride in a known path**: the new ride is `added`, the old activity stays as an orphan.
- **Order of two rides in the same minute**: the first one converted has the plain id. From then on both ids are fixed by the hash in the index and in the activity files.
- **Copies** stay `skipped` in every run; they are hashed each time, as they have no entry of their own.
- **Orphans**: entries whose content is no longer in the source. They are reported and kept; an activity is never deleted because its source is gone. When its file is there but cannot be read, the file is `failed` and the activity is not an orphan. `doctor` only compares paths.
- **Failures** leave any existing activity file and index entry untouched.
- **Interrupted run**: activity files already written are complete (atomic rename). The index is written at the end; a file written without an index entry is simply written again by the next run.
- The source is only ever opened for reading. Archives are read member by member into memory.

## 12. Zones and CSV (`zones.py`, `export.py`)

### 12.1 Time in zones from a histogram

`time_in_zones(histogram, bounds) -> list[float]` returns `len(bounds) + 1` values. A bound is the first value of the next zone: value `v` falls into slot `k` where `k` is the number of bounds `<= v`.

- Heart rate, 5 bounds: slots are below Z1, Z1, Z2, Z3, Z4, Z5. Values above the maximum heart rate count as Z5.
- Power, 6 bounds: slots are Z1 to Z7. Seconds at 0 W count as Z1, as Garmin counts them; `power.coasting_s` shows them separately.

### 12.2 Where the bounds come from

- **Device zones** (default): `device_settings.hr_zone_bounds` gives the first five values (the sixth is max heart rate). `device_settings.power_zone_bounds` gives its values above 0 in strictly increasing order, at most six.
- **Zones file** (`--zones FILE`): JSON, written by hand or by another program.

```json
{
  "zones_version": 1,
  "hr": [
    {"valid_from": "2025-01-01", "sport": null, "bounds": [80, 100, 120, 140, 160]},
    {"valid_from": "2026-01-01", "sport": "running", "bounds": [90, 110, 130, 150, 170]}
  ],
  "power": [
    {"valid_from": "2025-01-01", "ftp_w": 200, "percent_ftp": [55, 75, 90, 105, 120, 150]}
  ]
}
```

- An entry applies from `valid_from` (local date of the activity) until the next entry. For heart rate an entry for the activity's sport wins over a general one.
- Power bounds are `ftp_w × percent / 100`, rounded half up.
- An activity before the first entry gets empty zone columns.
- An invalid zones file ends the command with exit 2 and a message naming the entry.

### 12.3 CSV columns

Comma-separated, UTF-8, header row, one row per activity sorted by start time.

1. The old columns, same names and formats as `zones.csv`: `Date` (local date), `Distance in km` (2 decimals), `Duration (total)`, `Time in Z1` … `Time in Z5` (heart rate, `hh:mm:ss`), `Duration (moving)`.
2. Then: `id`, `start_time_local`, `sport`, `sub_sport`, `timer_time_s`, `moving_time_s`, `distance_km`, `ascent_m`, `avg_hr`, `max_hr`, `avg_power_w`, `normalized_power_w`, `work_kj`, `hr_below_z1_s`, `hr_z1_s` … `hr_z5_s`, `power_z1_s` … `power_z7_s`, `best_power_5s_w`, `best_power_1min_w`, `best_power_5min_w`, `best_power_20min_w`, `best_power_60min_w`, `hr_zone_bounds`, `power_zone_bounds`, `zones_source` (`device` or `file`), `flags`.

Two differences from the old script, stated in the README: zone times are counted over timer time (not only above 4.8 km/h), and the zones come from the device or the zones file (not from constants in the code). `Duration (total)` is elapsed time and `Duration (moving)` is timer time, as before.

## 13. Tests

- The test data comes from `tests/fitbuilder.py`, which writes small FIT activity files with the official SDK's encoder: records at chosen times with chosen values, timer events, sessions, laps, device info, zone settings, Garmin-style time in zones. All values are invented. **No real activity belongs in the repository**: it would contain a GPS track and health data.
- `pytest` runs everything except the tests marked `collection`.
- `pytest -m collection` converts the folder named in `FITZONES_TEST_SOURCE` and is skipped without it. It checks that every activity file converts and validates, that a second `sync` takes less than 5 seconds and writes nothing, and that record counts and heart rate and power sums equal those of `fitdecode`, an independent decoder.
- The same run compares with Garmin's own numbers. For at least 95 % of the files every zone must differ by no more than the larger of 60 s and 3 % of timer time; normalized power must differ by no more than 5 W for at least 90 %. The rest is listed. Small differences are expected, mostly from the handling of pauses.
- `sync` is tested to leave the source folder byte-identical, including file times.

## 14. Design decisions

**The document holds facts, not judgements.** Everything in it follows from the FIT file and the package version. Numbers that depend on personal thresholds (time in one's own zones, training stress, intensity factor) are left out, except where the device stored them itself. The histograms make up for it: time in any zone is a sum over a slice, so a changed threshold never requires a new conversion.

**Device settings are copied, not trusted.** Zones, FTP and maximum heart rate in the files can be factory defaults, detected automatically, or differ between two devices of the same person. They serve as a starting point and a cross-check; `--zones` with dated entries is the way to apply one's own.

**Timer time is the basis** of histograms and best efforts, because Garmin counts that way and the results can be compared. Moving time is reported separately.

**The series keeps the device's recording times.** It is not resampled, since some watches record irregularly; each sample is weighted by its duration instead. One array per field keeps the file compact and is easy to load into data tools.

**The id describes the ride,** because the file names of an original export (`12345678901_ACTIVITY.fit`) say nothing to a reader, and neither do the names devices give. Only a name that already has the form of an id is kept: it usually comes from Garmin Connect, which knows more than the file, such as a type changed after the upload. Every other name is ignored, so that a ride gets the same id however its file is called.

**An id never changes** once it is in an output folder, because other programs use it as their key. That includes the ids of version 2.0.0, which were file names. The SHA-256 of the FIT file identifies the content for good.

**The id cannot always match Garmin Connect.** The file has the offset of the device's clock, which can be wrong after travelling or a change to summer time; Garmin Connect corrects it by the position. Doing the same would need a map of the time zones, which the standard library does not have. A type changed in Garmin Connect is not written into the original file either.

**Input is read-only and nothing disappears.** Version 1 moved and deleted input files. Version 2 never writes to the source folder, reads archives in place and keeps activities whose source is gone.

**Garmin's official FIT SDK for Python** decodes the files. It is released together with every update of the FIT profile, keeps unknown messages, verifies checksums, merges separately stored heart rate data and includes an encoder for the tests. fitparse, used by version 1, is no longer maintained. fitdecode stays as a second opinion in the collection test. Only `fitreader.py` imports the SDK, so it can be replaced in one place.

**The SDK is a dependency and never part of this repository.** It is under Garmin's FIT Protocol License Agreement, which does not allow redistributing it or placing it under a licence that forces its source open. Hence the MIT licence for fitzones and the installation from PyPI. A single-file binary that bundles the SDK would redistribute it; Garmin's terms have to be checked before anyone publishes one. The agreement also forbids using the SDK for benchmarking, so do not publish speed comparisons. (This is a developer's reading, not legal advice.)

**A port to another language** has the JSON Schema as its contract. Garmin publishes no official SDK for every language, so such a port may need another decoder.

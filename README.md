# fitzones

Turns Garmin `.fit` activity files into **one structured JSON file per activity** and exports them as CSV.

The JSON file is meant as the single source of truth for an activity: summary numbers, best efforts, histograms of heart rate and power, laps, pauses and the full time series. Everything in it follows from the FIT file alone. Nothing depends on personal thresholds, so time in any heart rate or power zone can be computed later from the histograms without touching the FIT file again.

fitzones only ever reads its input. It never moves, changes or deletes a FIT file.

## Install

Python 3.12 or newer. fitzones is installed from a clone of this repository:

```
git clone https://github.com/stefanstifter/fitzones.git
cd fitzones
python3 -m venv .venv
.venv/bin/pip install .
. .venv/bin/activate
fitzones --version
```

Without activating the environment, call the command as `.venv/bin/fitzones`. The installation brings one dependency, Garmin's official [FIT SDK for Python](https://github.com/garmin/fit-python-sdk).

## Daily use

```
fitzones sync --source /path/to/fit-files --out /path/to/data
```

- Scans the source folder (sub-folders and `.zip` archives included) for `.fit` files.
- Converts only files that are new or changed. Files it already knows are not even opened, so a run without changes is quick.
- Writes into the output folder (default: `data` in the current folder), which must not be the source folder or lie inside it.

```
data/
  activities/2026/2026-01-01_1100_gravel_cycling.json
  index.json            one summary row per activity
  export/activities.csv written by fitzones export csv
```

### From Garmin Connect

Open an activity in Garmin Connect, choose "Export Original" and put the zip file into a folder as it is, for example `12345678901.zip` with `12345678901_ACTIVITY.fit` inside. Then sync that folder:

```
$ fitzones sync --source ~/garmin-zips --out data
added    2026-01-01_1100_mountain_biking
1 added, 0 updated, 0 unchanged, 0 skipped, 0 failed, 0 orphans
```

There is nothing to unpack or rename. The id is the local start date and time of the ride and its type, named as in Garmin Connect. The next ride is one more zip file in the same folder and one more `sync`; a ride that is there twice, zipped or not, counts once.

### Ids

- A file whose name already has the form `2026-01-01_1100_mountain_biking.fit` keeps its name as id. For every other file the id is built from its content.
- An activity keeps its id once it is in the output folder, also when its file is renamed, moved or replaced by the zipped original.
- If two rides lead to the same id, the second one gets `_2` appended.
- The FIT file holds what the device knew. If you change the type in Garmin Connect afterwards, or the clock of the device was set to another time zone, the id differs from what Garmin Connect shows. Name the file yourself before the first sync if that matters.

### Settings

Source and output folder can also come from the environment (`FITZONES_SOURCE`, `FITZONES_OUT`) or from a `fitzones.toml` in the current folder. A command line option wins over the environment, the environment over the file.

```toml
source = "/path/to/fit-files"
out = "/path/to/data"
jobs = 4
```

## Commands

| Command | Does |
|---|---|
| `fitzones sync --source DIR` | Converts new or changed files. `--force` converts everything again, `--dry-run` only reports, `--jobs N` sets the number of parallel conversions. |
| `fitzones convert FILE [-o FILE.json]` | Converts a single `.fit` file, or a `.zip` archive with one FIT file inside, to standard output or a file, without touching the index. |
| `fitzones list` | Lists converted activities. Filters: `--sport`, `--sub-sport`, `--since`, `--until`, `--has-power`, `--has-hr`, `--limit`. |
| `fitzones show ID` | Shows one activity. `ID` may be a unique beginning of an id. With `--json` it prints the document without the time series; `--series` includes it. |
| `fitzones export csv` | Writes one row per activity to `<out>/export/activities.csv` (`-o FILE`, or `-o -` for standard output). Filters: `--sport`, `--since`, `--until`. `--zones FILE` sets the zones, see below. |
| `fitzones doctor` | Checks every activity file and that index and files agree. The full check against the schema needs the Python package `jsonschema` in the same environment; without it only the top-level structure is checked. With `--source` it also lists activities whose FIT file is gone. `--rebuild-index` rebuilds `index.json` from the activity files. |
| `fitzones schema` | Prints the JSON Schema of the activity document. |

`sync` creates the JSON files, so there is no JSON export; `export` turns them into other formats, at present CSV.

Every command accepts `--out DIR`, `--config FILE` and `--quiet`. With `--json`, `sync`, `list`, `show` and `doctor` print exactly one JSON value on standard output instead of text. `convert` and `schema` produce JSON anyway and ignore the option; `export` does not have it. Progress and warnings go to standard error. `fitzones COMMAND --help` lists all options.

Exit codes: `0` success, `1` at least one file failed or a check found problems, `2` wrong usage or configuration.

## The activity document

One file per activity, with one top-level member per line, so the first lines show the summary and the long time series comes last.

| Member | Content |
|---|---|
| `schema_version`, `id`, `source` | Version, id (see above) and where the document came from, including the SHA-256 of the FIT file. |
| `activity` | Sport, start time (UTC and local), durations, distance, climbing. |
| `devices` | Recorder, heart rate source (strap or wrist), power meter, all external sensors. |
| `device_settings`, `device_summary` | What the device had configured (zones, FTP, max heart rate) and computed (averages, normalized power, its own time in zones), copied unchanged. |
| `summary` | Averages, maxima, normalized power, work, coverage, first and second half; computed by fitzones. |
| `best_efforts` | Highest average power and heart rate for durations from 1 s to 4 h. |
| `histograms` | Seconds per bpm and per watt, counted over timer time. |
| `flags` | Data problems, for example `no_hr`, `hr_wrist`, `power_partial`, `recording_gaps`. |
| `laps`, `pauses` | As recorded. |
| `series` | The time series, one array per field. |

The exact definition is the JSON Schema: `fitzones schema`, or `src/fitzones/schema/activity.schema.json`. `schema_version` only changes when a field is renamed, removed or changes meaning; readers should ignore members they do not know.

Missing values are `null`, never `0`. Computation rules are described in `docs/implementation-spec.md`.

## Using the output in another program

fitzones runs where the FIT files are. The JSON it writes can be used anywhere, for example in a script, a notebook or a database import. The consumer needs neither fitzones nor the FIT files.

- **Start with `index.json`.** Its `activities` array has one entry per activity with the key numbers, the `path` of the activity file relative to the output folder, and `source.sha256`, the hash of the FIT file.
- **Read the activity file** for everything else. Check `schema_version` first and validate against the JSON Schema (`fitzones schema > activity.schema.json`) if you want to be strict.
- **Fetch only what is new.** `sync` is incremental and can run as often as you like, for example from cron. `fitzones sync --json` lists the activity files written by that run under `written`. A consumer that compares with `index.json` instead should import an activity again when its `source.sha256`, `schema_version` or `compute_version` has changed; the last one is raised when a new fitzones version computes numbers differently.
- **Compute zones yourself.** Time in a zone is the sum of a slice of the histogram, so changed thresholds need no new conversion.
- **Nothing disappears by itself.** When a FIT file is gone from the source folder, its activity stays in the output and is reported as an orphan.

Each file is written completely or not at all, so a reader never sees half a file. `index.json` is written at the end of a run.

The activity files are personal data: they contain GPS tracks, heart rate, body weight and device serial numbers. Keep that in mind before you put them on a server.

## Zones in the CSV

The CSV contains time in five heart rate zones and seven power zones per activity. A boundary is the first value of the next zone: with the bounds `80 100 120 140 160`, a heart rate of 120 is already zone 3.

By default the zones are the ones the device had configured on the day of the activity. With `--zones FILE` they come from a zones file instead:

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

An entry applies from `valid_from` until the next one. For heart rate, an entry for the activity's sport wins over a general one. Activities before the first entry get empty zone columns.

## Changes from version 1

Version 1 was the script `time-in-zones.py`. Version 2 replaces it.

- The columns of the old `zones.csv` are still the first columns of the CSV, with the same names and formats.
- Zone times are counted over timer time, as Garmin does. Version 1 counted only time above 4.8 km/h.
- Zones come from the device settings in each file or from a zones file. Version 1 had them as constants in the code.
- The CSV is rewritten completely on every export. Version 1 appended to it.
- Input files stay where they are. Version 1 deleted `.zip` files and moved `.fit` files to `done/`.

## Development

```
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

The tests build small synthetic FIT files with the SDK's encoder; no real activity is needed.

A longer regression run converts a whole folder of real files and compares the results with Garmin's own numbers and with a second decoder:

```
FITZONES_TEST_SOURCE=/path/to/fit-files .venv/bin/pytest -m collection -s
```

How fitzones works inside, and why: `docs/implementation-spec.md`.

## Licence

fitzones is released under the MIT licence, see `LICENSE`.

That covers fitzones only. Garmin's FIT SDK, which fitzones depends on, stays under Garmin's FIT Protocol License Agreement. It is installed from PyPI and is not included in this repository.

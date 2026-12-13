# Changelog

## 2.1.0

A folder of zip files as Garmin Connect's "Export Original" delivers them can be used as the source directly, with nothing to unpack or rename.

- The id of a new activity comes from the ride: `<local date>_<HHMM>_<type>`, with the type named as in Garmin Connect. A file whose name already has this form keeps its name as id. Other file names no longer become the id.
- Activities already in an output folder keep their id, whatever it looks like, and are not converted again. To get the new ids for them, sync into an empty output folder.
- Two rides that lead to the same id both get converted; the second one has `_2` appended. Before, it failed as `duplicate id`.
- A renamed or moved source file is recognised by its content and stays connected to its activity. Before, it was reported as a duplicate and the activity as an orphan.
- Copies of a ride are recognised before they are converted.
- When a file is replaced by one with another ride (other start time), the new ride becomes an activity of its own and the old one is kept. Before, the old one was overwritten. A file named like an id is still updated in place.
- Encrypted and damaged archives are reported as failed and no longer end the run. Archives without a FIT file are listed as skipped (`no_fit_file`).
- `convert` also takes a zip archive with one FIT file.
- `schema_version` and `compute_version` are unchanged.

## 2.0.0

A rewrite as the installable package and command `fitzones`.

- The repository is renamed from `cycling-activities-analyzer` to `fitzones`.
- One JSON document per activity with summary, best efforts, heart rate and power histograms, laps, pauses and time series, described by a JSON Schema (`schema_version` 1).
- `sync` converts only new or changed files and never writes to the source folder; `.zip` archives are read in place.
- New commands: `sync`, `convert`, `list`, `show`, `export csv`, `doctor`, `schema`.
- Reads FIT files with Garmin's official FIT SDK for Python instead of fitparse.
- CSV export keeps the old `zones.csv` columns first and adds power zones, best efforts and more. Zone times are counted over timer time; zones come from the device settings or a zones file.
- Removed `time-in-zones.py`. Input files are no longer moved or deleted.
- Released under the MIT licence. Garmin's FIT SDK remains under Garmin's FIT Protocol License Agreement and is a dependency, not part of this repository.

# Changelog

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

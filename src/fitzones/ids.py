"""The id of an activity: <local date>_<HHMM>_<type>."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

ID_NAME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4}_[a-z][a-z0-9_]*")

# (sport, sub-sport) in the FIT file -> type key in Garmin Connect, where the
# general rule in activity_type() does not already give it.
GARMIN_TYPES = {
    ("cycling", "bmx"): "bmx",
    ("cycling", "cyclocross"): "cyclocross",
    ("cycling", "downhill"): "downhill_biking",
    ("cycling", "e_bike_fitness"): "e_bike_fitness",
    ("cycling", "e_bike_mountain"): "e_bike_mountain",
    ("cycling", "gravel_cycling"): "gravel_cycling",
    ("cycling", "indoor_cycling"): "indoor_cycling",
    ("cycling", "mountain"): "mountain_biking",
    ("cycling", "recumbent"): "recumbent_cycling",
    ("cycling", "road"): "road_biking",
    ("cycling", "track_cycling"): "track_cycling",
    ("cycling", "virtual_activity"): "virtual_ride",
    ("e_biking", "e_bike_fitness"): "e_bike_fitness",
    ("e_biking", "e_bike_mountain"): "e_bike_mountain",
    ("running", "indoor_running"): "indoor_running",
    ("running", "obstacle"): "obstacle_run",
    ("running", "street"): "street_running",
    ("running", "track"): "track_running",
    ("running", "trail"): "trail_running",
    ("running", "treadmill"): "treadmill_running",
    ("running", "ultra"): "ultra_run",
    ("running", "virtual_activity"): "virtual_run",
    ("walking", "casual_walking"): "casual_walking",
    ("walking", "indoor_walking"): "indoor_walking",
    ("walking", "speed_walking"): "speed_walking",
    ("swimming", "lap_swimming"): "lap_swimming",
    ("swimming", "open_water"): "open_water_swimming",
    ("rowing", "indoor_rowing"): "indoor_rowing",
    ("training", "cardio_training"): "indoor_cardio",
    ("fitness_equipment", "cardio_training"): "indoor_cardio",
    ("rock_climbing", "bouldering"): "bouldering",
    ("rock_climbing", "indoor_climbing"): "indoor_climbing",
    ("cross_country_skiing", "skate_skiing"): "skate_skiing_ws",
    ("alpine_skiing", "backcountry"): "backcountry_skiing_snowboarding_ws",
    ("snowboarding", "backcountry"): "backcountry_skiing_snowboarding_ws",
}
GARMIN_SPORTS = {
    "alpine_skiing": "resort_skiing_snowboarding_ws",
    "cross_country_skiing": "cross_country_skiing_ws",
    "ice_skating": "skating_ws",
    "multisport": "multi_sport",
    "snowboarding": "resort_skiing_snowboarding_ws",
    "snowshoeing": "snow_shoe_ws",
}
# These sports say little; the sub-sport (yoga, elliptical, ...) says more.
VAGUE_SPORTS = {None, "generic", "training", "fitness_equipment"}


def activity_type(sport: str | None, sub_sport: str | None) -> str:
    """The type as Garmin Connect names it, such as mountain_biking."""
    known = GARMIN_TYPES.get((sport, sub_sport)) or GARMIN_SPORTS.get(sport)
    if known:
        return known
    name = sport
    if sport in VAGUE_SPORTS and sub_sport not in (None, "generic"):
        name = sub_sport
    if name in (None, "generic"):
        return "other"
    name = re.sub(r"[^a-z0-9_]", "_", name.lower())
    # A number is a sport that this version of the SDK does not know.
    return name if name[:1].isalpha() else "other"


def id_from_name(file_name: str) -> str | None:
    """The file's name without extension if it already has the form of an id."""
    stem = file_name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return stem if ID_NAME.fullmatch(stem) else None


def activity_id(
    file_name: str,
    start: datetime,
    utc_offset_s: int | None,
    sport: str | None,
    sub_sport: str | None,
) -> str:
    """The id for a file: its name if that is one, else built from the ride.

    ``start`` is in UTC; without a known offset the id uses UTC as well.
    """
    local = start + timedelta(seconds=utc_offset_s or 0)
    return (id_from_name(file_name)
            or f"{local:%Y-%m-%d_%H%M}_{activity_type(sport, sub_sport)}")


def free_id(wanted: str, taken) -> str:
    """``wanted``, or with _2, _3, ... appended if another ride has it."""
    candidate, number = wanted, 1
    while candidate in taken:
        number += 1
        candidate = f"{wanted}_{number}"
    return candidate

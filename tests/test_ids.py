from datetime import datetime, timezone

import pytest

from fitzones.ids import activity_id, activity_type, free_id, id_from_name

START = datetime(2026, 1, 1, 23, 30, 59, tzinfo=timezone.utc)


@pytest.mark.parametrize("sport, sub_sport, expected", [
    ("cycling", "mountain", "mountain_biking"),
    ("cycling", "gravel_cycling", "gravel_cycling"),
    ("cycling", "road", "road_biking"),
    ("cycling", "indoor_cycling", "indoor_cycling"),
    ("cycling", "generic", "cycling"),
    ("cycling", "commuting", "cycling"),
    ("cycling", None, "cycling"),
    ("running", "generic", "running"),
    ("running", "trail", "trail_running"),
    ("swimming", "open_water", "open_water_swimming"),
    ("training", "cardio_training", "indoor_cardio"),
    ("training", "yoga", "yoga"),
    ("cross_country_skiing", "generic", "cross_country_skiing_ws"),
    ("snowboarding", "generic", "resort_skiing_snowboarding_ws"),
    ("hiking", "generic", "hiking"),
    ("generic", "generic", "other"),
    (None, None, "other"),
    ("200", "201", "other"),
])
def test_type_is_named_as_in_garmin_connect(sport, sub_sport, expected):
    assert activity_type(sport, sub_sport) == expected


@pytest.mark.parametrize("name, expected", [
    ("2026-01-01_1100_road_biking.fit", "2026-01-01_1100_road_biking"),
    ("sub/2026-01-01_1100_running.FIT", "2026-01-01_1100_running"),
    ("a.zip/in/2026-01-01_1100_running.fit", "2026-01-01_1100_running"),
    ("12345678901_ACTIVITY.fit", None),
    ("2026-01-01-11-00-00.fit", None),
    ("2026-01-01_1100.fit", None),
    ("2026-01-01_1100_road_biking (1).fit", None),
    ("2026-01-01_1100_running.zip/12345678901_ACTIVITY.fit", None),
    ("ride", None),
])
def test_only_names_in_the_form_of_an_id_are_kept(name, expected):
    assert id_from_name(name) == expected


def test_id_uses_the_local_start():
    def build(offset):
        return activity_id("x.fit", START, offset, "cycling", "mountain")

    assert build(3600) == "2026-01-02_0030_mountain_biking"
    assert build(-18000) == "2026-01-01_1830_mountain_biking"
    assert build(None) == "2026-01-01_2330_mountain_biking"


def test_name_wins_over_the_content():
    assert activity_id("2026-01-01_1100_road_biking.fit", START, 0,
                       "running", None) == "2026-01-01_1100_road_biking"


def test_free_id_counts_up():
    assert free_id("a", {}) == "a"
    assert free_id("a", {"a"}) == "a_2"
    assert free_id("a", {"a", "a_2"}) == "a_3"

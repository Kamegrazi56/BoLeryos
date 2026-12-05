"""« Longue fouille pendant sommeil » (GRAZI-150) : durée choisie selon le réveil du bot, réglage enregistré."""

from datetime import datetime, timedelta

import pytest

from app.excavations import DURATIONS, ExcavationError, validate
from app.long_excavation import longer_duration, sleep_after
from app.planning import TIMEZONE
from app.planning import validate as validate_planning

MONDAY = datetime(2026, 11, 9, tzinfo=TIMEZONE)


def _at(hhmm: str, day: int = 0) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return MONDAY + timedelta(days=day, hours=h, minutes=m)


def _plan(stop: str = "23:00", wake: str = "10:00", offset=(0, 0), enabled: bool = True) -> dict:
    """Lundi de 08:00 à `stop`, mardi à partir de `wake` : le bot dort entre les deux."""
    days = {"mon": [{"start": "08:00", "end": stop}], "tue": [{"start": wake, "end": "23:00"}]}
    return validate_planning({"enabled": enabled, "days": days, "offset_min": offset[0], "offset_max": offset[1]})


def test_the_example_of_the_player_gives_a_12_hour_excavation():
    """Arrêt à 23 h, réveil à 10 h, Fouilles de 3 h : la dernière part à 22 h 20 (réglée sur 3 h elle finirait à 1 h 20)."""
    assert longer_duration(3, DURATIONS, _at("22:20"), 5, _plan()) == (12, _at("10:00", 1))


def test_an_excavation_that_leaves_room_for_a_relaunch_before_the_pause_is_left_alone():
    assert longer_duration(3, DURATIONS, _at("17:00"), 5, _plan()) is None  # finit à 20 h, relance à 20 h 05 : pas la dernière


def test_the_minimum_delay_decides_whether_the_relaunch_still_fits_before_the_pause():
    assert longer_duration(3, DURATIONS, _at("19:55"), 4, _plan()) is None  # relance à 22 h 59, dans la plage
    assert longer_duration(3, DURATIONS, _at("19:55"), 5, _plan()) is not None  # relance à 23 h 00 : trop tard


@pytest.mark.parametrize("stop,wake,now,expected", [
    ("23:00", "10:00", "22:00", 12),   # 12 h finit à 10 h
    ("23:00", "04:00", "22:00", 6),    # 6 h finit à 4 h
    ("21:00", "20:00", "20:30", 24),   # 24 h finit à 20 h 30, tout près du réveil de 20 h
    ("21:00", "17:00", "20:30", 24),   # 24 h finit à 20 h 30 le lendemain, à 3 h 30 du réveil de 17 h : la plus proche
])
def test_the_duration_ending_closest_to_the_wake_up_is_chosen(stop, wake, now, expected):
    chosen = longer_duration(3, DURATIONS, _at(now), 0, _plan(stop, wake))
    assert (chosen[0] if chosen else 3) == expected


def test_nothing_changes_when_the_set_duration_is_already_the_closest():
    lunch = validate_planning({"enabled": True, "days": {"mon": [{"start": "08:00", "end": "12:00"}, {"start": "14:00", "end": "20:00"}]},
                               "offset_min": 0, "offset_max": 0})
    assert longer_duration(3, DURATIONS, _at("11:00"), 0, lunch) is None  # 3 h finit à 14 h, pile au réveil de la pause


def test_a_duration_shorter_than_the_set_one_is_never_chosen():
    plan = _plan("23:00", "04:00")  # réveil à 4 h : 6 h serait le plus proche pour un départ à 22 h, mais la Fouille est réglée sur 12 h
    assert longer_duration(12, DURATIONS, _at("22:00"), 0, plan) is None  # 12 h reste la plus proche parmi 12 h et 24 h
    assert longer_duration(24, DURATIONS, _at("22:00"), 0, plan) is None


def test_a_tie_goes_to_the_shorter_duration():
    plan = _plan("23:00", "10:00")  # fins à 1 h, 7 h, 13 h : 7 h et 13 h sont à 3 h du réveil de 10 h
    assert longer_duration(3, (3, 9, 15), _at("22:00"), 0, plan) == (9, _at("10:00", 1))


@pytest.mark.parametrize("plan", [_plan(enabled=False), validate_planning({"enabled": True})])
def test_without_a_planning_nothing_changes(plan):
    assert longer_duration(3, DURATIONS, _at("22:20"), 5, plan) is None


def test_touching_or_overlapping_windows_make_a_single_one():
    plan = validate_planning({"enabled": True, "days": {
        "mon": [{"start": "08:00", "end": "14:00"}, {"start": "14:00", "end": "20:00"}, {"start": "19:00", "end": "22:00"}],
        "tue": [{"start": "09:00", "end": "12:00"}]}, "offset_min": 0, "offset_max": 0})
    assert sleep_after(plan, _at("09:00")) == (_at("22:00"), _at("09:00", 1))


def test_a_bot_outside_a_window_has_no_pause_to_prepare():
    assert sleep_after(_plan(), _at("07:00")) is None


def test_the_wake_up_includes_the_random_offset_of_the_planning():
    plan = _plan(offset=(10, 30))
    until, wake = sleep_after(plan, _at("22:00"))  # type: ignore[misc]
    assert wake != _at("10:00", 1) and abs(wake - _at("10:00", 1)) <= timedelta(minutes=30)
    assert longer_duration(3, DURATIONS, _at("22:00"), 0, plan)[1] == wake  # type: ignore[index]


def test_the_setting_is_off_by_default_kept_and_must_be_yes_or_no():
    base = {"duration": 3, "units": {"Mineur": 10}, "delay_min": 0, "delay_max": 0}
    assert validate(base)["long_sleep"] is False
    assert validate({**base, "long_sleep": True})["long_sleep"] is True
    with pytest.raises(ExcavationError, match="Longue fouille pendant sommeil"):
        validate({**base, "long_sleep": "oui"})

"""Recyclage des ruines : réglages, lecture des textes du jeu (relevés du 2026-12-02), choix de la planète la plus proche."""

import pytest

from app.ruins import (RuinError, RuinStore, arrives_in_time, assign_planets, cap_quantity, expected_window, is_wave_popup,
                       parse_address, parse_expire, parse_maximum, parse_popup, parse_rules, parse_travel, validate)

POPUP = "Ruée de ruines\nNouvelle vague détectée\nChamps de ruines apparus\n12\nDébut de vague\n10:00\nFin de vague au plus tard\n11:00"
RULES = "Ruines par vague\n12\nCadence\n180–260 min\nPlafond\n40 recycleurs par mission\nDurée d’affichage\n30–40 min"


def test_the_wave_popup_is_recognised_and_its_count_read():
    assert is_wave_popup(POPUP) and not is_wave_popup("Annonce Steam")
    assert parse_popup(POPUP) == {"count": 12} and parse_popup("Nouvelle vague détectée") == {"count": None}


def test_expiry_maximum_and_travel_texts_of_the_real_game():
    assert parse_expire("Expire dans 57:47") == 57 * 60 + 47
    assert parse_expire("Expire dans 1:02:10") == 3730 and parse_expire("Expirée") is None
    assert parse_maximum("Maximum : 4 recycleurs") == 4 and parse_maximum("Maximum : 1 recycleur") == 1 and parse_maximum("rien") is None
    assert parse_travel("41 min 55 s") == 2515 and parse_travel("1 h 16 min 56 s") == 4616 and parse_travel("—") is None
    assert parse_address("Ruines d’événement T62 38 97") == "T62 38 97" and parse_address("Planète libre") is None


def test_the_event_rules_window_is_read():
    assert parse_rules(RULES) == {"per_wave": 12, "cadence_min": 180, "cadence_max": 260, "ceiling": 40, "display_min": 30, "display_max": 40}
    assert parse_rules("texte sans rapport") == {}


def test_settings_are_validated_and_completed():
    assert validate({})["unit"] == "I" and validate({"unit": "II", "mode": "max"})["mode"] == "max"
    for bad in ({"unit": "III"}, {"mode": "tous"}, {"count": 0}, {"count": True}, {"margin_s": -1},
                {"cadence_min": 300, "cadence_max": 200}, {"cadence_auto": "oui"}):
        with pytest.raises(RuinError):
            validate(bad)
    with pytest.raises(RuinError):
        validate("pas un dictionnaire")


def test_quantity_never_exceeds_stock_maximum_or_ceiling():
    assert cap_quantity(10, 6, 4, 40) == 4 and cap_quantity(10, 3, 4, 40) == 3 and cap_quantity(10, 50, None, 40) == 10
    assert cap_quantity(100, 50, None, 40) == 40 and cap_quantity(5, 0, 4, None) == 0


def test_arrival_must_come_before_the_expiry_with_the_margin():
    assert arrives_in_time(1000, 1200, 120) is True and arrives_in_time(1100, 1200, 120) is False
    assert arrives_in_time(None, 1200, 120) is None and arrives_in_time(1000, None, 120) is None


def test_the_nearest_planet_gets_each_ruin_and_the_stock_is_shared():
    travel = {("p1", "A"): 100, ("p2", "A"): 50, ("p1", "B"): 10, ("p2", "B"): 500, ("p1", "C"): 20, ("p2", "C"): 30}
    plan, skipped = assign_planets(["A", "B", "C"], {"p1": 5, "p2": 4}, travel, {"A": 4, "B": 4, "C": 4}, {"A": 1000, "B": 1000, "C": 1000}, 60)
    assert plan == {"A": ("p2", 4), "B": ("p1", 4), "C": ("p1", 1)} and skipped == {}  # p2 vide après A, p1 n'a plus que 1 pour C


def test_a_ruin_that_cannot_be_reached_in_time_or_without_stock_is_skipped_with_a_reason():
    plan, skipped = assign_planets(["A", "B"], {"p1": 4}, {("p1", "A"): 900, ("p1", "B"): 100}, {"A": 4, "B": 4}, {"A": 800, "B": 800}, 60)
    assert plan == {"B": ("p1", 4)} and "expiration" in skipped["A"]
    plan, skipped = assign_planets(["A", "B"], {"p1": 4}, {("p1", "A"): 100, ("p1", "B"): 100}, {"A": 4, "B": 4}, {"A": 500, "B": 900}, 60)
    assert plan == {"A": ("p1", 4)} and "plus de recycleurs" in skipped["B"]  # la ruine la plus pressée passe d'abord


def test_an_unreadable_travel_is_a_last_resort_and_none_wanted_means_the_whole_stock():
    plan, _ = assign_planets(["A"], {"p1": 3, "p2": 7}, {("p2", "A"): None, ("p1", "A"): 900}, {"A": None}, {"A": 5000}, 60)
    assert plan == {"A": ("p1", 3)}
    plan, _ = assign_planets(["A"], {"p1": 3}, {("p1", "A"): None}, {"A": None}, {"A": None}, 60)
    assert plan == {"A": ("p1", 3)}


def test_the_next_wave_window_follows_the_cadence_read_in_the_game_or_typed_by_hand():
    settings = {"cadence_auto": True, "cadence_min": 10, "cadence_max": 20}
    assert expected_window(settings, {"cadence_min": 180, "cadence_max": 260}, 1000.0) == (1000 + 180 * 60, 1000 + 260 * 60)
    assert expected_window({**settings, "cadence_auto": False}, {"cadence_min": 180, "cadence_max": 260}, 1000.0) == (1600.0, 2200.0)
    assert expected_window(settings, None, None) is None and expected_window({**settings, "cadence_auto": False, "cadence_min": None}, None, 5.0) is None


def test_the_store_keeps_settings_and_the_wave_after_a_restart(tmp_path):
    store = RuinStore(str(tmp_path))
    store.replace({"unit": "II", "mode": "max", "count": 7})
    store.signal_wave("pop-up", 12, now=1234.0)
    again = RuinStore(str(tmp_path))
    assert again.get()["unit"] == "II" and again.get()["mode"] == "max" and again.get()["count"] == 7
    assert again.state()["pending"] == {"at": 1234.0, "source": "pop-up", "count": 12} and again.persistent
    assert RuinStore(None).persistent is False

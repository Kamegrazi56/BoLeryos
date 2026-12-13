"""« Relancer ensemble » (GRAZI-254) : les Fouilles de même durée repartent et arrivent ensemble ; la Fouille avec Mira Venn
(durée réduite) part plus tard pour arriver avec les autres ; la réduction est mesurée sur le jeu, jamais devinée."""

import time

import pytest

from app.excavation_sync import DEFER, GO, WAIT, decide, join_window, measure_cut, new_cycle, next_wake, serving_order
from app.excavations import ExcavationError, validate

from .test_excavator import BASE, CONCORDE, EGIDE, TEAM, _bot, _launched, _run, _scan, _set

T0 = 1_800_000_000.0


def _slot(planet: str, index: int, duration: int = 12, mira: bool = False) -> dict:
    return {"planet": planet, "index": index, "duration": duration, "units": TEAM, "mira": mira, "common": True}


def _entry(slot: int, cycle: float, ready: float, duration: int = 12, planet: str = "P") -> dict:
    return {"planet": planet, "slot": slot, "duration": duration, "site": f"S{slot}", "end": cycle + duration * 3600, "ready": ready, "cycle": cycle}


WANTED = [_slot("P", 0, mira=True), _slot("P", 1), _slot("P", 2)]


# ------------------------------------------------------------------------------------------ décisions pures
def test_nobody_running_means_a_new_group_start():
    assert decide(WANTED[1], WANTED, [], T0, None) == (GO, None)


def test_a_free_place_waits_for_the_others_once_the_group_start_is_over():
    running = [_entry(1, T0, T0 + 43_500), _entry(2, T0, T0 + 43_800)]
    now = T0 + 3 * 3600  # la Fouille 0 a fini tôt, les autres tournent encore
    assert decide(WANTED[0], WANTED, running, now, None) == (WAIT, T0 + 43_800)  # relançable quand la dernière aura fini


def test_a_free_place_may_still_join_a_group_start_that_has_just_begun():
    running = [_entry(1, T0, T0 + 43_500)]
    assert decide(WANTED[2], WANTED, running, T0 + 60, None)[0] == GO
    assert decide(WANTED[2], WANTED, running, T0 + join_window(12) + 1, None)[0] == WAIT


def test_the_catch_up_window_follows_the_duration_so_a_latecomer_does_not_hold_the_group_back():
    assert [join_window(h) for h in (3, 6, 12, 24)] == [1080, 2160, 2700, 2700]  # 10 % de la durée, entre 10 et 45 min
    assert join_window(1) == 600
    wanted = [_slot("P", 0, 3), _slot("P", 1, 3)]
    running = [_entry(0, T0, T0 + 3 * 3600 + 200, duration=3)]
    assert decide(wanted[1], wanted, running, T0 + 15 * 60, None)[0] == GO  # 15 min de retard sur 3 h : encore accepté
    assert decide(wanted[1], wanted, running, T0 + 40 * 60, None) == (WAIT, T0 + 3 * 3600 + 200)  # 40 min (cas de Kael) : le groupe n'attend pas


def test_the_option_off_keeps_every_excavation_on_its_own_schedule():
    running = [_entry(1, T0, T0 + 43_500)]
    assert decide(WANTED[0], WANTED, running, T0 + 3 * 3600, None, enabled=False) == (GO, None)


def test_different_durations_are_different_schedules_wanted_by_the_player():
    wanted = [_slot("P", 0, 3), _slot("P", 1, 12), _slot("P", 2, 12)]
    running = [_entry(1, T0, T0 + 43_500)]
    assert decide(wanted[0], wanted, running, T0 + 3 * 3600, None)[0] == GO  # seule de sa durée : son propre rythme
    assert decide(wanted[2], wanted, running, T0 + 3 * 3600, None)[0] == WAIT  # même durée que la Fouille 1 : groupe


def test_a_lone_excavation_is_never_held():
    lone = [_slot("P", 0)]
    assert decide(lone[0], lone, [_entry(5, T0, T0 + 99)], T0 + 5 * 3600, None) == (GO, None)


def test_mira_leaves_later_by_the_duration_she_saves_so_that_everyone_arrives_together():
    running = [_entry(1, T0, T0 + 43_500), _entry(2, T0, T0 + 43_800)]
    gain = 12 * 3600 * 0.03  # 1 296 s : une Fouille de 12 h finit en 11 h 38
    assert decide(WANTED[0], WANTED, running, T0 + 60, 0.03) == (DEFER, pytest.approx(T0 + gain))
    assert decide(WANTED[0], WANTED, running, T0 + gain + 1, 0.03)[0] == GO
    assert decide(WANTED[0], WANTED, running, T0 + join_window(12) + gain + 1, 0.03)[0] == WAIT
    assert decide(WANTED[1], WANTED, [_entry(2, T0, T0 + 99)], T0 + 60, 0.03)[0] == GO  # les autres ne sont jamais retardées


def test_mira_is_not_delayed_when_her_reduction_is_unknown():
    running = [_entry(1, T0, T0 + 43_500)]
    assert decide(WANTED[0], WANTED, running, T0 + 60, None)[0] == GO


def test_mira_goes_last_only_when_her_reduction_is_known():
    assert [w["index"] for w in serving_order(WANTED, 0.03, True)] == [1, 2, 0]
    assert [w["index"] for w in serving_order(WANTED, None, True)] == [0, 1, 2]
    assert [w["index"] for w in serving_order(WANTED, 0.03, False)] == [0, 1, 2]
    alone = [_slot("P", 0, 3, mira=True), _slot("P", 1, 12)]
    assert [w["index"] for w in serving_order(alone, 0.03, True)] == [0, 1]  # Mira seule de sa durée : jamais retardée


def test_the_group_start_is_the_one_of_the_excavations_already_running():
    assert new_cycle(WANTED[1], WANTED, [_entry(2, T0 + 100, T0 + 9)], T0 + 500) == T0 + 100
    assert new_cycle(WANTED[1], WANTED, [], T0 + 500) == T0 + 500


def test_an_old_tracking_without_a_start_still_gives_one():
    old = {"planet": "P", "slot": 1, "duration": 12, "site": "S", "end": T0 + 12 * 3600, "ready": T0 + 12 * 3600 + 60}
    assert new_cycle(WANTED[2], WANTED, [old], T0) == T0


def test_the_next_wake_is_the_hour_mira_may_leave():
    running = [_entry(1, T0, T0 + 43_500), _entry(2, T0, T0 + 43_800)]
    assert next_wake(WANTED, running, T0 + 60, 0.03, True) == pytest.approx(T0 + 1296)
    assert next_wake(WANTED, running, T0 + 60, None, True) is None
    assert next_wake(WANTED, running, T0 + 3000, 0.03, True) is None  # déjà l'heure : le passage la lance


# ------------------------------------------------------------------------------------------ mesure de la réduction
def test_the_reduction_is_measured_from_the_end_time_the_game_shows():
    entry = {**_entry(0, T0, T0 + 99), "hero": True, "launched_at": T0, "duration": 12}
    mission = {"origin": "P", "site": "S0", "left": 12 * 3600 * 0.97 - 600, "duration": 12}  # lue 10 min après le lancement
    tracked, cut = measure_cut([entry], [mission], T0 + 600)
    assert cut == 0.03 and tracked[0]["measured"] is True
    assert measure_cut(tracked, [mission], T0 + 700) == (tracked, None)  # une Fouille n'est mesurée qu'une fois


@pytest.mark.parametrize("extra,left", [({"hero": False}, 1000), ({"launched_at": None}, 1000), ({}, None), ({}, 12 * 3600 * 3)])
def test_the_reduction_is_not_guessed_from_unreliable_readings(extra, left):
    entry = {**_entry(0, T0, T0 + 99), "hero": True, "launched_at": T0, **extra}
    _tracked, cut = measure_cut([entry], [{"origin": "P", "site": "S0", "left": left, "duration": 12}], T0)
    assert cut is None


# ------------------------------------------------------------------------------------------ réglages
def test_the_option_is_on_by_default_and_must_be_yes_or_no():
    assert validate({**BASE, "delay_min": 0, "delay_max": 0})["sync"] is True
    assert validate({**BASE, "delay_min": 0, "delay_max": 0, "sync": False})["sync"] is False
    with pytest.raises(ExcavationError):
        validate({**BASE, "delay_min": 0, "delay_max": 0, "sync": "oui"})


# ------------------------------------------------------------------------------------------ dans le faux jeu
def test_a_place_freed_early_waits_for_the_group_then_everyone_leaves_together(game_client, game):
    _scan(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 2}])
    _run(game_client)
    store = _bot(game_client).excavations
    assert len(_launched(game)) == 2 and all("cycle" in t and "launched_at" in t for t in store.tracked())
    old = time.time() - 3 * 3600  # le départ groupé date de 3 h ; la Fouille 1 est finie, la 2 tourne encore
    store.set_tracked([{**t, "cycle": old, "ready": time.time() - 5 if t["slot"] == 0 else t["ready"]} for t in store.tracked()])
    game.set_exc(active=[{"origin": EGIDE, "site": "M68 75 95", "hours": 6, "end_in": 3600}])
    summary = _run(game_client)
    assert len(_launched(game)) == 2 and "1 Fouille(s) retenue(s)" in summary and "prochain départ groupé" in summary
    game.set_exc(active=[])  # la dernière a fini : tout le groupe repart dans le même passage
    store.set_tracked([{**t, "ready": time.time() - 5} for t in store.tracked()])
    assert _run(game_client).startswith("2 Fouille(s) lancée(s)") and len(_launched(game)) == 4


def test_with_the_option_off_an_early_place_is_relaunched_alone(game_client, game):
    _scan(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 2}], sync=False)
    _run(game_client)
    store = _bot(game_client).excavations
    store.set_tracked([{**t, "cycle": time.time() - 3 * 3600, "ready": time.time() - 5 if t["slot"] == 0 else t["ready"]} for t in store.tracked()])
    game.set_exc(active=[{"origin": EGIDE, "site": "M68 75 95", "hours": 6, "end_in": 3600}])
    assert _run(game_client).startswith("1 Fouille(s) lancée(s)") and len(_launched(game)) == 3


def test_the_bot_measures_mira_then_sends_her_later_to_arrive_with_the_others(game_client, game):
    _scan(game_client)
    game.set_exc(mira_cut=0.1)  # le jeu raccourcit la Fouille avec Mira de 10 % (ici 6 h → 5 h 24)
    _set(game_client, mira=EGIDE, planets=[{"name": EGIDE, "copies": 2}])
    store = _bot(game_client).excavations
    _run(game_client)  # réduction encore inconnue : Mira part avec les autres
    assert [a["mira"] for a in _launched(game)] == [True, False] and store.mira_cut() is None
    _run(game_client)  # la lecture de « Missions en cours » donne la fin réelle de la Fouille avec Mira
    assert store.mira_cut() == pytest.approx(0.1, abs=0.002)
    game.set_exc(active=[], mira_busy=False)  # nouveau tour
    store.set_tracked([])
    summary = _run(game_client)
    assert [a["mira"] for a in _launched(game)][2:] == [False] and "avec Mira Venn) partira à" in summary  # seule l'autre part
    assert _bot(game_client).excavator.next_due() == pytest.approx(time.time() + 6 * 3600 * 0.1, abs=60)
    store.set_tracked([{**t, "cycle": time.time() - 2200} for t in store.tracked()])  # l'heure de Mira est passée
    assert _run(game_client).startswith("1 Fouille(s) lancée(s)") and _launched(game)[-1]["mira"] is True


def test_an_excavation_started_by_hand_holds_the_free_place_until_the_next_group_start(game_client, game):
    _scan(game_client)
    game.set_exc(active=[{"origin": EGIDE, "site": "M58 80 21", "hours": 6, "end_in": 3000}])  # lancée à la main, il y a ~5 h
    _set(game_client, mira="")
    summary = _run(game_client)
    assert _launched(game) == [] and "1 Fouille(s) retenue(s)" in summary  # la place libre attend le prochain départ groupé


# ------------------------------------------------------------------------------------------ emplacement gardé pour Mira (GRAZI-254, vu sur Kael)
def test_the_closest_site_is_kept_for_mira_while_she_waits_for_her_hour():
    from app.excavation_sync import site_reserve

    assert site_reserve(WANTED, [], 0.035, True) == {"P": 1}
    assert site_reserve(WANTED, [_entry(0, T0, T0 + 9)], 0.035, True) == {}  # Mira déjà partie : rien à garder
    assert site_reserve(WANTED, [], None, True) == {} and site_reserve(WANTED, [], 0.035, False) == {}


def test_with_a_single_free_site_mira_gets_it_and_the_other_excavation_of_the_planet_does_not_take_it(game_client, game):
    """Kael, 13/12/2026 : Colonie 2 n'a qu'un emplacement libre ; Mira, servie après les autres, le trouvait pris."""
    _scan(game_client)
    _set(game_client, mira=EGIDE, planets=[{"name": CONCORDE, "copies": 1}, {"name": EGIDE, "copies": 2}])
    store = _bot(game_client).excavations
    store.set_mira_cut(0.1)  # réduction déjà mesurée : Mira part après les autres (6 h × 10 % = 36 min)
    game.set_exc(active=[{"origin": "9-169-Strate", "site": "M68 75 95", "hours": 6, "end_in": 3600}])  # Egide n'a plus qu'un site libre
    summary = _run(game_client)
    assert [a["planet"] for a in _launched(game)] == [CONCORDE], summary  # le site d'Egide est gardé : la Fouille 2 ne le prend pas
    assert "avec Mira Venn) partira à" in summary
    store.set_tracked([{**t, "cycle": time.time() - 2200} for t in store.tracked()])  # l'heure de Mira est passée
    _run(game_client)
    mira = _launched(game)[-1]
    assert (mira["planet"], mira["target"], mira["mira"]) == (EGIDE, "M58 80 21", True), _launched(game)

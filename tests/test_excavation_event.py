"""Évènement de Fouilles « Appel des profondeurs » (GRAZI-289) : lecture des objectifs et choix de la durée."""

import time

import pytest

from app.excavation_event import (END_MARGIN_SECONDS, active_event, choose_duration, family_of, pre_event_duration, refresh_due,
                                  remaining, summary, upcoming_event)

from .test_excavator import EGIDE, _bot, _launched, _run, _scan, _set

NOW = 1_800_000_000.0
DAY = 86400


def _mission(family: str | None = None, progress: float = 0, target: float = 5, scope: str = "solo", **manifest) -> dict:
    m = {"source": "excavation_event", "scope": scope, **manifest}
    if family:
        m["family"] = family
    return {"manifest": m, "progress": progress, "target": target, "completed": progress >= target}


def _cache(missions: list[dict], fetched: float = NOW, ends: float = NOW + 5 * DAY, availability: str | None = "active") -> dict:
    entry = {"id": "ev1", "title": "Appel des profondeurs", "archetype": "excavation_event", "starts_at": (NOW - DAY) * 1000,
             "ends_at": ends * 1000, "availability": availability, "missions": missions}
    return {"fetched_at": fetched * 1000, "entries": [entry]}


# ------------------------------------------------------------------------------------------ lecture des objectifs
def test_families_follow_the_game_rules():
    assert family_of({"source": "excavation_event", "metric": "completed_by_duration", "durationHours": 12}) == "duration_12h"
    assert family_of({"source": "excavation_event", "metric": "completed_with_hero", "heroId": "mira_venn"}) == "mira"
    assert family_of({"source": "excavation_event", "metric": "completed_hours"}) == "cumulative_hours"
    assert family_of({"source": "excavation_event", "family": "duration_3h"}) == "duration_3h"
    assert family_of({"source": "debris_rush", "family": "duration_3h"}) is None
    assert family_of({"source": "excavation_event", "metric": "completed_by_duration", "durationHours": 5}) is None


def test_the_solo_goal_is_the_highest_tier_and_alliance_goals_are_ignored():
    missions = [_mission("duration_3h", 4, t) for t in (2, 5, 10, 20, 40)] + [_mission("duration_3h", 99, 500, scope="alliance")]
    event = active_event(_cache(missions), NOW)
    assert event["families"]["duration_3h"] == {"progress": 4, "goal": 40, "tiers": 5, "done": 1, "targets": [2, 5, 10, 20, 40]}
    assert event["ends_at"] == NOW + 5 * DAY and event["fetched_at"] == NOW


@pytest.mark.parametrize("availability, ends", [("upcoming", NOW + DAY), ("ended_claimable", NOW - 1), ("active", NOW - 1)])
def test_an_event_not_running_is_ignored(availability, ends):
    assert active_event(_cache([_mission("duration_3h")], ends=ends, availability=availability), NOW) is None


def test_an_empty_or_foreign_cache_gives_no_event():
    assert active_event({"fetched_at": None, "entries": []}, NOW) is None
    other = _cache([_mission("duration_3h")])
    other["entries"][0]["archetype"] = "debris_rush"
    assert active_event(other, NOW) is None


def test_excavations_finishing_after_the_reading_are_deducted():
    event = active_event(_cache([_mission("duration_3h", 2, 5), _mission("mira", 0, 3), _mission("duration_24h", 1, 1)]), NOW)
    tracked = [{"event": "ev1", "duration": 3, "end": NOW + 100, "hero": True},  # pas encore compté par le jeu
               {"event": "ev1", "duration": 3, "end": NOW - 100, "hero": False},  # fini avant la lecture : déjà compté
               {"event": None, "duration": 3, "end": NOW + 100, "hero": False}]  # lancé avant l'évènement
    assert remaining(event, tracked) == {"duration_3h": 2, "mira": 2, "duration_24h": 0}
    assert summary(event, remaining(event, tracked))["goals"][0] == {"family": "duration_3h", "progress": 2, "goal": 5, "left": 2, "targets": [5]}


def test_the_missions_page_is_opened_only_during_the_event_when_the_reading_is_old():
    event = {"id": "ev1"}
    assert not refresh_due(_cache([], fetched=NOW - 60), event, NOW)
    assert refresh_due(_cache([], fetched=NOW - 3600), event, NOW)
    assert not refresh_due({"fetched_at": None, "entries": []}, None, NOW)  # hors évènement : seul le bouton ouvre la page


def test_the_followed_event_is_found_by_its_id():
    cache = _cache([_mission("duration_3h")])
    assert active_event(cache, NOW, "ev1")["id"] == "ev1" and active_event(cache, NOW, "autre") is None


# ------------------------------------------------------------------------------------------ choix de la durée
LEFT = {"duration_3h": 10, "duration_6h": 2, "duration_12h": 0, "duration_24h": 3, "mira": 4}


def test_mira_takes_the_shortest_duration_while_her_goal_is_open():
    assert choose_duration(True, LEFT, NOW, NOW + 5 * DAY, None, 0) == (3, "objectif Mira")
    assert choose_duration(True, {**LEFT, "mira": 0}, NOW, NOW + 5 * DAY, None, 0)[0] == 6  # Mira faite : comme les autres


def test_by_day_the_cheapest_next_tier_comes_first():
    """18/12 : réussir le plus de missions — chaque palier est une mission, le moins cher en heures passe d'abord."""
    assert choose_duration(False, LEFT, NOW, NOW + 5 * DAY, None, 0) == (6, "palier le plus proche")  # 2 × 6 h < 10 × 3 h < 3 × 24 h
    targets = {"duration_3h": [2, 5, 10], "duration_6h": [2], "duration_24h": [1, 3]}
    # 3 h : 10 − 10 restantes = 0 faite, prochain palier 2 → 6 h de Fouilles ; 24 h : 0 faite, palier 1 → 24 h ; 6 h : 2 × 6 = 12 h
    assert choose_duration(False, LEFT, NOW, NOW + 5 * DAY, None, 0, targets=targets)[0] == 3
    assert choose_duration(False, {**LEFT, "duration_3h": 8}, NOW, NOW + 5 * DAY, None, 0, targets=targets)[0] == 3  # 2 faites → palier 5
    assert choose_duration(False, {**LEFT, "duration_3h": 0}, NOW, NOW + 5 * DAY, None, 0, targets=targets)[0] == 6


def test_all_goals_done_gives_the_longest_duration_that_ends_in_time():
    done = dict.fromkeys(LEFT, 0)
    assert choose_duration(False, done, NOW, NOW + 5 * DAY, None, 0) == (24, "objectifs faits : le plus d'heures")
    assert choose_duration(False, done, NOW, NOW + 8 * 3600, None, 0)[0] == 6  # 12 h finirait après l'évènement


def test_nothing_is_chosen_when_no_duration_ends_before_the_event():
    assert choose_duration(False, LEFT, NOW, NOW + 3 * 3600 + END_MARGIN_SECONDS - 1, None, 0) is None


def test_a_needed_duration_that_would_end_after_the_event_is_skipped():
    left = {"duration_24h": 3, "duration_6h": 1}
    assert choose_duration(False, left, NOW, NOW + 20 * 3600, None, 0)[0] == 6


def test_at_night_the_duration_ends_near_the_wake_up():
    sleep = (NOW + 1800, NOW + 11 * 3600)  # pause dans 30 min, réveil dans 11 h
    assert choose_duration(False, LEFT, NOW, NOW + 5 * DAY, sleep, 0) == (24, "palier le plus proche")  # 3 h et 6 h : vides la nuit
    left = {"duration_3h": 5, "duration_12h": 2}
    assert choose_duration(False, left, NOW, NOW + 5 * DAY, sleep, 0) == (12, "palier le plus proche")
    only_short = {"duration_3h": 5}  # 3 h laisserait la place vide 8 h : la nuit prend 12 h, les 3 h attendent le jour
    assert choose_duration(False, only_short, NOW, NOW + 5 * DAY, sleep, 0) == (12, "nuit (objectifs courts gardés pour le jour)")
    assert choose_duration(True, LEFT, NOW, NOW + 5 * DAY, sleep, 0) == (12, "Mira, nuit")


def test_in_the_evening_a_duration_ending_while_the_bot_sleeps_is_avoided():
    """Plan prévu de Kael (18/12) : des Fouilles de 6 h lancées à 18 h finissaient à minuit, places vides jusqu'à 8 h."""
    sleep = (NOW + 4.5 * 3600, NOW + 12.5 * 3600)  # 18 h → coucher à 22 h 30, réveil à 6 h 30
    left = {"duration_3h": 5, "duration_6h": 1, "duration_12h": 2}
    # 6 h (palier le moins cher) finirait à minuit : évitée ; 3 h finit avant le coucher (relance possible) : choisie
    assert choose_duration(False, left, NOW, NOW + 5 * DAY, sleep, 0) == (3, "palier le plus proche")
    late = (NOW + 2 * 3600, NOW + 10 * 3600)  # 20 h 30 : même 3 h finirait pendant le sommeil
    assert choose_duration(False, left, NOW, NOW + 5 * DAY, late, 0) == (12, "palier le plus proche")  # finit près du réveil


def test_far_from_the_pause_the_day_rule_applies():
    sleep = (NOW + 10 * 3600, NOW + 20 * 3600)
    assert choose_duration(True, LEFT, NOW, NOW + 5 * DAY, sleep, 0) == (3, "objectif Mira")


# ------------------------------------------------------------------------------------------ avant l'ouverture (17/12)
def test_an_announced_event_is_found_with_its_opening_time():
    cache = _cache([], availability="upcoming")
    cache["entries"][0]["starts_at"] = (NOW + 3600) * 1000
    assert upcoming_event(cache, NOW)["starts_at"] == NOW + 3600
    assert active_event(cache, NOW) is None
    assert upcoming_event(_cache([]), NOW) is None  # déjà ouvert


def test_before_the_opening_excavations_end_just_after_it():
    opening = NOW + 20 * 3600
    assert pre_event_duration(False, NOW, opening, None) == (24, "avant l'ouverture, compte dès le début")
    assert pre_event_duration(True, NOW, opening, 0.03) == (24, "avant l'ouverture, Mira finit juste après")
    assert pre_event_duration(True, NOW, NOW + 2 * 3600, 0.03)[0] == 3  # Mira : la plus courte qui finit après l'ouverture
    assert pre_event_duration(True, NOW, NOW + 2.8 * 3600, None)[0] == 6  # 3 h − 10 % (prudence) finirait avant l'ouverture
    assert pre_event_duration(False, NOW, NOW + 25 * 3600, None) is None  # trop tôt : réglages habituels
    assert pre_event_duration(False, NOW, NOW - 60, None) is None  # déjà ouvert


# ------------------------------------------------------------------------------------------ passage complet (faux jeu)
def _runtime_entry(missions: list[dict]) -> dict:
    now_ms = time.time() * 1000
    return {"event": {"id": "ev1", "title": "Appel des profondeurs", "starts_at": now_ms - 3600_000, "ends_at": now_ms + 5 * DAY * 1000,
                      "rules_manifest": {"eventArchetype": "excavation_event"}},
            "availability": "active",
            "missions": [{"id": f"m{i}", "match_manifest": m["manifest"], "progress": m["progress"], "target_value": m["target"],
                          "completed": m["completed"], "claimed": False} for i, m in enumerate(missions)]}


def _search(client) -> dict:
    r = client.post("/api/excavations/event/search")
    assert r.status_code == 200, r.text
    return r.json()


def test_without_a_search_the_bot_follows_no_event(game_client, game):
    _scan(game_client)
    game.set_runtime_events([_runtime_entry([_mission("duration_3h", 0, 3)])])
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}])
    _run(game_client)
    assert [a["hours"] for a in _launched(game)] == [6]  # durée réglée : la recherche est manuelle


def test_the_search_button_finds_the_next_event_or_says_there_is_none(game_client, game):
    _scan(game_client)
    found = _search(game_client)
    assert found["event"]["id"] is None and "Aucun évènement" in found["event"]["search_note"]
    game.set_runtime_events([_runtime_entry([_mission("duration_3h", 1, 3)])])
    found = _search(game_client)
    assert found["event"]["title"] == "Appel des profondeurs" and found["event"]["search_note"].startswith("Trouvé")
    assert found["event"]["goals"][0]["progress"] == 1 and any(e["archetype"] == "excavation_event" for e in found["seen"])


def test_during_the_event_the_bot_picks_each_duration_and_launches_them_alone(game_client, game):
    _scan(game_client)
    game.set_runtime_events([_runtime_entry([_mission("mira", 0, 2), _mission("duration_3h", 0, 3), _mission("duration_24h", 0, 1)])])
    _set(game_client, planets=[{"name": EGIDE, "copies": 2}])  # réglées sur 6 h, Mira avec la Fouille 1 (2 sites libres)
    _search(game_client)
    summary_text = _run(game_client)
    launched = _launched(game)
    assert [(a["hours"], a["mira"]) for a in launched] == [(3, True), (3, False)], summary_text  # 2 × 3 h < 24 h : palier le moins cher
    event = _bot(game_client).excavations.event()
    assert event["title"] == "Appel des profondeurs" and [g["family"] for g in event["goals"]] == ["duration_3h", "duration_24h", "mira"]
    assert all(t["event"] == "ev1" for t in _bot(game_client).excavations.tracked())


def test_with_the_option_off_the_settings_apply(game_client, game):
    _scan(game_client)
    game.set_runtime_events([_runtime_entry([_mission("duration_3h", 0, 3)])])
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}])
    _search(game_client)
    game_client.put("/api/excavations/event", json={"enabled": False})
    _run(game_client)
    assert [a["hours"] for a in _launched(game)] == [6]


def test_the_day_before_the_opening_the_bot_launches_24_hour_excavations(game_client, game):
    _scan(game_client)
    entry = _runtime_entry([])
    now_ms = time.time() * 1000
    entry["event"].update({"starts_at": now_ms + 10 * 3600_000, "ends_at": now_ms + 6 * DAY * 1000})
    entry["availability"] = "upcoming"
    game.set_runtime_events([entry])
    _set(game_client, planets=[{"name": EGIDE, "copies": 2}])
    _search(game_client)
    summary_text = _run(game_client)
    assert [(a["hours"], a["mira"]) for a in _launched(game)] == [(12, True), (24, False)], summary_text  # Mira : 12 h > 10 h
    store = _bot(game_client).excavations
    assert store.event()["title"] == "Appel des profondeurs" and store.event_running()
    assert all(t["event"] == "ev1" for t in store.tracked())


def test_the_event_tab_has_a_single_switch_that_the_excavations_tab_keeps(game_client):
    r = game_client.put("/api/excavations/event", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    _set(game_client)  # enregistrer l'onglet Fouilles ne recoche pas la case
    assert game_client.get("/api/excavations/event").json()["enabled"] is False
    game_client.put("/api/excavations/event", json={"enabled": True})
    assert _bot(game_client).excavations.get()["event_auto"] is True


def test_without_the_day_before_option_the_settings_apply_until_the_opening(game_client, game):
    _scan(game_client)
    entry = _runtime_entry([])
    now_ms = time.time() * 1000
    entry["event"].update({"starts_at": now_ms + 10 * 3600_000, "ends_at": now_ms + 6 * DAY * 1000})
    entry["availability"] = "upcoming"
    game.set_runtime_events([entry])
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}], mira="")
    _search(game_client)
    game_client.put("/api/excavations/event", json={"pre": False})
    _run(game_client)
    assert [a["hours"] for a in _launched(game)] == [6] and not _bot(game_client).excavations.event_running()


def test_event_settings_are_checked(game_client):
    assert game_client.put("/api/excavations/event", json={"margin_min": 90}).json()["margin_min"] == 90
    assert game_client.put("/api/excavations/event", json={"margin_min": 5000}).status_code == 422
    _set(game_client)  # l'onglet Fouilles ne change pas la marge
    assert game_client.get("/api/excavations/event").json()["margin_min"] == 90


# ------------------------------------------------------------------------------------------ plan prévu (18/12)
def _plan_event(goals: dict, starts: float, ends: float) -> dict:
    return {"id": "ev1", "starts_at": starts, "ends_at": ends,
            "goals": [{"family": f, "progress": 0, "goal": g} for f, g in goals.items()]}


def test_the_plan_replays_the_bot_rules_until_every_goal_is_reached():
    from app.excavation_plan import simulate

    goals = {"duration_3h": 6, "duration_6h": 3, "duration_24h": 2, "mira": 4}
    plan = simulate(_plan_event(goals, NOW, NOW + 3 * DAY), [], 3, True, 0.035, 60, 3600, True, None, NOW)
    first = [lane[0] for lane in plan["lanes"]]
    assert first[0]["mira"] and first[0]["hours"] == 3 and first[0]["phase"] == "objectifs"  # Mira au plus court
    assert all(g["reached"] for g in plan["goals"])  # tout est atteint avant la fin
    after = [it for lane in plan["lanes"] for it in lane if it["start"] > max(g["reached"] for g in plan["goals"])]
    assert after and all(it["phase"] == "heures" for it in after)
    assert all(it["end"] <= NOW + 3 * DAY - 3600 for lane in plan["lanes"] for it in lane)  # marge respectée


def test_the_plan_starts_with_the_day_before_and_counts_running_excavations():
    from app.excavation_plan import simulate

    opening = NOW + 20 * 3600
    running = [{"end": NOW + 3600, "duration": 3, "hero": False}]
    plan = simulate(_plan_event({}, opening, opening + 2 * DAY), running, 2, False, None, 0, 3600, True, None, NOW)
    assert plan["lanes"][0][0]["start"] == NOW + 3600 and plan["lanes"][0][0]["phase"] == "veille"  # après la Fouille en cours
    assert plan["lanes"][1][0]["phase"] == "veille" and plan["lanes"][1][0]["hours"] == 24
    assert plan["goals"] == [] and plan["hours"] > 0


def test_the_plan_waits_for_the_bot_to_wake_up():
    from app.excavation_plan import simulate

    plan_settings = {"enabled": True, "offset_min": 0, "offset_max": 0,
                     "days": {d: [{"start": "08:00", "end": "20:00"}] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}}
    # pendant l'évènement, les Fouilles suivent le planning de l'évènement quand il est coché
    plan = simulate(_plan_event({"duration_3h": 30}, NOW, NOW + 3 * DAY), [], 1, False, None, 0, 3600, True, None, NOW,
                    event_plan=plan_settings)
    from datetime import datetime
    from app import planning
    hours = {datetime.fromtimestamp(it["start"], planning.TIMEZONE).hour for it in plan["lanes"][0]}
    assert all(8 <= h < 20 for h in hours)  # aucun départ pendant le sommeil du bot


def test_the_event_api_gives_the_plan(game_client, game):
    _scan(game_client)
    game.set_runtime_events([_runtime_entry([_mission("duration_3h", 0, 3)])])
    _set(game_client, planets=[{"name": EGIDE, "copies": 2}])
    plan = _search(game_client)["plan"]
    assert len(plan["lanes"]) == 2 and plan["goals"][0]["family"] == "duration_3h" and plan["goals"][0]["reached"]



# ------------------------------------------------------------------------------------------ paliers connus avant l'ouverture (18/12)
def test_the_tiers_of_an_announced_event_are_kept():
    from app.excavation_event import pre_summary

    cache = _cache([_mission("duration_6h", 0, t) for t in (1, 3, 6)], availability="upcoming")
    cache["entries"][0]["starts_at"] = (NOW + 3600) * 1000
    coming = upcoming_event(cache, NOW)
    assert coming["families"]["duration_6h"]["targets"] == [1, 3, 6]
    goal = pre_summary(coming)["goals"][0]
    assert (goal["family"], goal["goal"], goal["targets"]) == ("duration_6h", 6, [1, 3, 6])


def test_without_readable_goals_the_durations_rotate():
    from app.excavation_event import has_duration_goals, rotation_duration

    assert not has_duration_goals({"families": {"fragments": {}}}) and has_duration_goals({"families": {"duration_6h": {}}})
    assert [rotation_duration(k) for k in range(5)] == [3, 6, 12, 24, 3]


def test_the_plan_reaches_the_cheap_tiers_first_and_shows_each_tier():
    from app.excavation_plan import simulate

    goals = [{"family": "duration_6h", "progress": 0, "goal": 6, "targets": [1, 3, 6]},
             {"family": "duration_24h", "progress": 0, "goal": 3, "targets": [1, 3]}]
    plan = simulate({"id": "ev1", "starts_at": NOW, "ends_at": NOW + 4 * DAY, "goals": goals}, [], 2, False, None, 0, 3600, True, None, NOW)
    first = sorted(it["hours"] for lane in plan["lanes"] for it in lane[:1])
    assert first == [6, 6]  # 1er palier 6 h (6 h) moins cher que le 1er palier 24 h (24 h)
    six = next(g for g in plan["goals"] if g["family"] == "duration_6h")
    assert six["targets"] == [1, 3, 6] and all(six["tiers"]) and six["tiers"] == sorted(six["tiers"])


def test_the_plan_rotates_durations_when_no_goal_is_known_during_the_event():
    from app.excavation_plan import simulate

    plan = simulate({"id": "ev1", "starts_at": NOW, "ends_at": NOW + 2 * DAY, "goals": []}, [], 4, False, None, 0, 3600, True, None, NOW)
    assert [lane[0]["hours"] for lane in plan["lanes"]] == [3, 6, 12, 24]


def test_before_the_day_before_the_plan_follows_the_long_excavation_while_asleep():
    from app.excavation_plan import simulate

    plan_settings = {"enabled": True, "offset_min": 0, "offset_max": 0,
                     "days": {d: [{"start": "08:00", "end": "20:00"}] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}}
    event = {"id": "ev1", "starts_at": NOW + 4 * DAY, "ends_at": NOW + 6 * DAY, "goals": []}
    plan = simulate(event, [], 1, False, None, 60, 3600, True, plan_settings, NOW, 3, long_sleep=True)
    before = [it for it in plan["lanes"][0] if it["phase"] == "réglages"]
    assert {it["hours"] for it in before} > {3}  # la dernière Fouille avant la pause est allongée, comme le fait le bot


# ------------------------------------------------------------------------------------------ planning de l'évènement (18/12)
ALL_DAY = {d: [{"start": "00:00", "end": "23:45"}] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}


def _follow(store, starts: float, ends: float) -> None:
    store.set_event({"id": "ev1", "title": "Appel des profondeurs", "starts_at": starts, "ends_at": ends, "fetched_at": None, "goals": []})


def test_event_relaunch_without_fresh_progress(game_client, game, monkeypatch):
    """Une lecture manquée ne doit pas regrouper la place libre avec la Fouille longue."""
    from unittest.mock import AsyncMock

    _scan(game_client)
    _set(game_client, duration=3, mira="", sync=True)
    bot = _bot(game_client)
    store = bot.excavations
    now = time.time()
    _follow(store, now - DAY, now + DAY)
    monkeypatch.setattr(bot.excavator, "_read_event", AsyncMock(return_value=None))
    monkeypatch.setattr(store, "night_wait", lambda slot=None: 0)
    game.set_exc(active=[{"origin": EGIDE, "site": "M58 80 21", "hours": 12, "end_in": 7200}])
    store.set_tracked([
        {"planet": EGIDE, "slot": 0, "site": "M58 80 21", "duration": 12, "end": now + 7200, "ready": now + 7300},
        {"planet": EGIDE, "slot": 1, "site": "M68 75 95", "duration": 3, "end": now - 600, "ready": now - 300},
    ])
    result = _run(game_client)
    assert [a["target"] for a in _launched(game)] == ["M68 75 95"], result


def test_the_event_schedule_applies_to_excavations_only_and_only_around_the_event(game_client):
    bot = _bot(game_client)
    store = bot.excavations
    bot.planning.replace({"enabled": True, "days": {}, "offset_min": 0, "offset_max": 0})  # planning général : jamais actif
    game_client.put("/api/excavations/event", json={"schedule": {"enabled": True, "days": ALL_DAY, "offset_min": 0, "offset_max": 0}})
    bot.scheduler._on = True
    try:
        _follow(store, time.time() + 3 * DAY, time.time() + 5 * DAY)  # ouverture dans 3 jours : hors veille
        assert store.event_schedule() is None and "hors planning" in bot.feature_pause("excavations")
        _follow(store, time.time() + 3600, time.time() + 5 * DAY)  # veille : le planning de l'évènement s'applique
        assert store.event_schedule() is not None
        assert bot.feature_pause("excavations") is None and "hors planning" in bot.feature_pause("constructions")
        bot.scheduler.update("excavations", {"enabled": True})
        assert bot.planning_pause() is None  # le jeu reste ouvert pour les Fouilles
        game_client.put("/api/excavations/event", json={"schedule": {"enabled": True, "days": {}, "offset_min": 0, "offset_max": 0}})
        assert "planning de l'évènement" in bot.feature_pause("excavations")  # aucune plage : les Fouilles attendent
        assert bot.planning_pause() is not None
    finally:
        bot.scheduler._on = False


def test_the_event_schedule_is_checked_and_kept_by_the_excavations_tab(game_client):
    bad = game_client.put("/api/excavations/event", json={"schedule": {"enabled": True, "days": {"mon": [{"start": "25:00", "end": "26:00"}]}}})
    assert bad.status_code == 422 and "Planning de l'évènement" in bad.text
    ok = game_client.put("/api/excavations/event", json={"schedule": {"enabled": True, "days": ALL_DAY, "offset_min": 0, "offset_max": 10}})
    assert ok.json()["schedule"]["offset_max"] == 10
    _set(game_client)  # l'onglet Fouilles ne touche pas au planning de l'évènement
    assert game_client.get("/api/excavations/event").json()["schedule"]["enabled"] is True


def test_the_plan_follows_the_event_schedule_from_the_day_before():
    from app.excavation_plan import simulate

    general = {"enabled": True, "offset_min": 0, "offset_max": 0,
               "days": {d: [{"start": "08:00", "end": "20:00"}] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}}
    own = {"enabled": True, "offset_min": 0, "offset_max": 0, "days": ALL_DAY}
    event = {"id": "ev1", "starts_at": NOW + 2 * DAY, "ends_at": NOW + 4 * DAY,
             "goals": [{"family": "duration_3h", "progress": 0, "goal": 40, "targets": [40]}]}
    restricted = simulate(event, [], 2, False, None, 0, 3600, True, general, NOW, event_plan=general)
    night = simulate(event, [], 2, False, None, 0, 3600, True, general, NOW, event_plan=own)
    always = simulate(event, [], 2, False, None, 0, 3600, True, general, NOW)  # sans planning de l'évènement : jour et nuit
    from datetime import datetime
    from app import planning
    def start_hours(result):
        return [datetime.fromtimestamp(item["start"], planning.TIMEZONE).hour for lane in result["lanes"]
                for item in lane if item["start"] >= event["starts_at"]]

    assert start_hours(restricted) and all(8 <= h < 20 for h in start_hours(restricted))
    for result in (night, always):
        assert any(h < 8 or h >= 20 for h in start_hours(result))
        assert all(h >= 6 for h in start_hours(result))
    before = [it for it in night["lanes"][0] if it["end"] <= NOW + DAY - 3600]  # avant la veille : planning général
    assert all(8 <= datetime.fromtimestamp(it["start"], planning.TIMEZONE).hour < 20 for it in before)



# ------------------------------------------------------------------------------------------ départ de la veille (18/12 : arrivée tôt dans la nuit)
def test_the_first_24_hour_excavation_arrives_15_minutes_after_the_opening():
    from app.excavation_event import approach_duration, arrival_at, veille_departure

    opening = NOW + 2 * DAY
    arrival = arrival_at(opening, "")  # par défaut : 15 min après l'ouverture
    assert veille_departure(arrival, False, None) == opening - DAY + 15 * 60  # part 23 h 45 avant l'ouverture
    assert veille_departure(arrival, True, 0.035) == opening + 15 * 60 - 24 * 3600 * 0.965  # Mira, plus courte, part plus tard
    departure = NOW + 5 * 3600
    assert approach_duration(NOW, 3, departure, 60) is None  # finit avant le départ : rien à changer
    assert approach_duration(NOW, 12, departure, 60) == 3  # longue fouille de nuit raccourcie : la place est libre à temps
    assert approach_duration(NOW + 3 * 3600, 3, departure, 60) == 0  # plus rien ne tient : la place attend le départ


def test_the_plan_launches_the_day_before_at_the_departure_hour_and_works_day_and_night():
    from app.excavation_plan import simulate
    from app import planning

    general = {"enabled": True, "offset_min": 0, "offset_max": 0,
               "days": {d: [{"start": "08:00", "end": "20:00"}] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}}
    opening = NOW + 3 * DAY
    event = {"id": "ev1", "starts_at": opening, "ends_at": opening + 2 * DAY,
             "goals": [{"family": "duration_3h", "progress": 0, "goal": 40, "targets": [40]}]}
    plan = simulate(event, [], 2, True, 0.035, 60, 3600, True, general, NOW, 3, True)
    veille = [next(it for it in lane if it["phase"] == "veille") for lane in plan["lanes"]]
    assert abs(veille[1]["start"] - (opening - DAY + 15 * 60)) < 120 and abs(veille[1]["end"] - (opening + 15 * 60)) < 120
    assert abs(veille[0]["end"] - (opening + 15 * 60)) < 120  # Mira arrive aussi 15 min après l'ouverture
    before = [it for lane in plan["lanes"] for it in lane if it["start"] < veille[1]["start"]]
    assert all(it["end"] <= veille[1]["start"] for it in before[1:]) or all(it["end"] <= opening for it in before)
    after = [it for it in plan["lanes"][1] if it["start"] >= opening]
    from datetime import datetime
    assert any(not 8 <= datetime.fromtimestamp(it["start"], planning.TIMEZONE).hour < 20 for it in after)  # relances la nuit


def test_the_bot_wakes_up_for_the_day_before_departure_even_when_asleep(game_client):
    bot = _bot(game_client)
    store = bot.excavations
    bot.planning.replace({"enabled": True, "days": {}, "offset_min": 0, "offset_max": 0})  # planning général : jamais actif
    bot.scheduler._on = True
    try:
        opening = time.time() + DAY + 3600  # départ de la veille dans 1 h 15
        _follow(store, opening, opening + 3 * DAY)
        assert 3600 < bot.feature_resume_in("excavations") < 2 * 3600  # réveil au départ de la veille, pas au planning
        assert any(abs(t - (opening - DAY + 15 * 60)) < 5 for t in bot.excavator.event_wakes())
        _follow(store, time.time() + DAY - 3600, time.time() + 4 * DAY)  # départ passé : jour et nuit
        assert bot.feature_pause("excavations") is None and "hors planning" in bot.feature_pause("constructions")
    finally:
        bot.scheduler._on = False



# ------------------------------------------------------------------------------------------ stratégie modifiable (18/12 soir)
def test_the_arrival_hour_is_chosen_on_the_opening_day():
    from datetime import datetime
    from app.excavation_event import arrival_at
    from app.planning import TIMEZONE

    opening = datetime(2026, 12, 23, 1, 0, tzinfo=TIMEZONE).timestamp()
    assert arrival_at(opening, "06:30") == datetime(2026, 12, 23, 6, 30, tzinfo=TIMEZONE).timestamp()
    assert arrival_at(opening, "01:05") == opening + 15 * 60  # trop tôt : la Fouille risquerait de ne pas compter
    assert arrival_at(opening, "") == arrival_at(opening, "25:00") == opening + 15 * 60


def _keys():
    return [{"planet": "P", "index": 0, "mira": True}, {"planet": "P", "index": 1, "mira": False}]


def test_the_strategy_starts_with_the_first_wave_arriving_at_the_chosen_hour():
    from app import excavation_strategy as st

    opening = NOW + 2 * DAY
    event = {"id": "ev1", "starts_at": opening, "ends_at": opening + 3 * DAY,
             "goals": [{"family": "duration_3h", "progress": 0, "goal": 10, "targets": [4, 10]}]}
    arrival = opening + 5 * 3600
    strategy = st.compute(event, _keys(), [], 0.035, 60, 3600, True, arrival, NOW)
    first = [lane["items"][0] for lane in strategy["lanes"]]
    assert first[1]["hours"] == 24 and abs(first[1]["start"] + DAY - arrival) < 2
    assert first[0]["hours"] == 24 and abs(first[0]["start"] + DAY * 0.965 - arrival) < 2  # Mira arrive aussi à l'heure choisie
    assert all(it["start"] >= arrival - DAY - 60 for lane in strategy["lanes"] for it in lane["items"])
    plan = st.evaluate(event, strategy, NOW)
    assert plan["lanes"][1][0]["phase"] == "veille" and plan["goals"][0]["reached"]


def test_event_nights_keep_the_first_wave_and_defer_relaunches(game_client, monkeypatch):
    from datetime import datetime
    from app import excavation_strategy as st
    from app.planning import TIMEZONE

    opening = datetime(2026, 12, 23, 1, tzinfo=TIMEZONE).timestamp()
    arrival = opening + 900
    bot = _bot(game_client)
    _follow(bot.excavations, opening, opening + 3 * DAY)
    event = bot.excavations.event()
    computed = st.compute(event, _keys(), [], 0.035, 60, 3600, True, arrival, opening - 2 * DAY)
    for lane in computed["lanes"]:
        first, *rest = lane["items"]
        duration = DAY * (0.965 if lane["mira"] else 1)
        assert abs(first["start"] + duration - arrival) <= 1
        assert rest and all(datetime.fromtimestamp(item["start"], TIMEZONE).hour >= 6 for item in rest)

    # Une stratégie enregistrée avant la mise à jour pouvait prévoir un départ à 4 h.
    old_departure = opening + 3 * 3600
    bot.excavations.set_strategy({"event_id": event["id"], "lanes": [
        {**_keys()[0], "items": [{"start": old_departure, "hours": 3, "launched": False}]}]})
    legacy = game_client.get("/api/excavations/event").json()["plan"]
    assert legacy["source"] == "strategy" and legacy["needs_recalculation"]
    with monkeypatch.context() as patch:
        patch.setattr(time, "time", lambda: old_departure)
        assert "repos nocturne" in bot.feature_pause("excavations")
        assert bot.feature_resume_in("excavations") == 7200
        assert bot.excavator._hold_until(_keys()[0], {}) == old_departure + 7200
        assert old_departure + 7200 in bot.excavator.event_wakes()
        patch.setattr(time, "time", lambda: old_departure + 7200)
        assert bot.feature_pause("excavations") is None


def test_editing_a_duration_shifts_the_next_departures_of_the_place():
    from app import excavation_strategy as st

    strategy = {"event_id": "ev1", "delay_s": 60, "cut": None, "lanes": [{"planet": "P", "index": 1, "mira": False, "items": [
        {"start": 1000, "hours": 24, "launched": True}, {"start": 1000 + DAY + 60, "hours": 3, "launched": False},
        {"start": 1000 + DAY + 3 * 3600 + 120, "hours": 3, "launched": False}]}]}
    edited = st.edit(strategy, [{"planet": "P", "index": 1, "items": [
        {"start": 1000, "hours": 3}, {"start": 1000 + DAY + 60, "hours": 6}, {"start": 1000 + DAY + 3 * 3600 + 120, "hours": 3}]}])
    items = edited["lanes"][0]["items"]
    assert items[0] == {"start": 1000, "hours": 24, "launched": True}  # déjà partie : inchangée
    assert items[1]["hours"] == 6 and items[2]["start"] == items[1]["start"] + 6 * 3600 + 60  # recalée
    removed = st.edit(strategy, [{"planet": "P", "index": 1, "items": [{"start": 1000, "hours": 24}, {"start": 1000 + DAY + 60, "hours": 3}]}])
    assert len(removed["lanes"][0]["items"]) == 2 and removed["edited"]
    with pytest.raises(ValueError):
        st.edit(strategy, [{"planet": "P", "index": 1, "items": [{"start": 1000, "hours": 5}]}])
    assert st.next_item(edited, "P", 1)["hours"] == 6 and st.next_item(edited, "Q", 0) is None


def test_the_event_schedule_is_taken_from_the_planned_departures():
    from datetime import datetime
    from app import excavation_strategy as st
    from app.planning import TIMEZONE

    t = datetime(2026, 12, 22, 1, 15, tzinfo=TIMEZONE).timestamp()
    strategy = {"lanes": [{"planet": "P", "index": 0, "mira": False, "items": [
        {"start": t, "hours": 24}, {"start": t + DAY + 60, "hours": 3}, {"start": t + DAY + 3 * 3600 + 120, "hours": 3}]}]}
    sched = st.schedule_from(strategy, t - 3600)
    assert sched["enabled"] and sched["days"]["tue"] == [{"start": "01:00", "end": "01:45"}]
    assert sched["days"]["wed"] == [{"start": "01:00", "end": "01:45"}, {"start": "04:00", "end": "04:45"}]


def test_the_bot_follows_the_saved_strategy(game_client, game):
    _scan(game_client)
    game.set_runtime_events([_runtime_entry([_mission("duration_3h", 0, 10), _mission("duration_6h", 0, 3)])])
    _set(game_client, planets=[{"name": EGIDE, "copies": 2}])
    _search(game_client)
    computed = game_client.post("/api/excavations/event/strategy").json()
    assert computed["plan"]["source"] == "strategy" and "Stratégie calculée" in computed["message"]
    store = _bot(game_client).excavations
    strategy = store.strategy()
    lanes = [{"planet": ln["planet"], "index": ln["index"], "items": [{"start": it["start"], "hours": it["hours"]} for it in ln["items"]]}
             for ln in strategy["lanes"]]
    lanes[1]["items"][0]["hours"] = 12  # le joueur change la première Fouille de la 2e place
    edited = game_client.put("/api/excavations/event/strategy", json={"lanes": lanes}).json()
    assert edited["plan"]["edited"] and "Modifications enregistrées" in edited["message"]
    _run(game_client)
    hours = [(a["hours"], a["mira"]) for a in _launched(game)]
    assert hours == [(strategy["lanes"][0]["items"][0]["hours"], True), (12, False)]  # durées de la stratégie
    assert all(ln["items"][0]["launched"] for ln in store.strategy()["lanes"])
    sched = game_client.post("/api/excavations/event/schedule").json()["schedule"]
    assert sched["enabled"] and any(sched["days"].values())
    assert game_client.delete("/api/excavations/event/strategy").json()["plan"]["source"] == "preview"


def test_a_planned_excavation_waits_for_its_hour(game_client, game):
    _scan(game_client)
    game.set_runtime_events([_runtime_entry([_mission("duration_3h", 0, 10)])])
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}], mira="")
    _search(game_client)
    store = _bot(game_client).excavations
    later = time.time() + 2 * 3600
    store.set_strategy({"event_id": "ev1", "delay_s": 0, "cut": None, "computed_at": time.time(),
                        "lanes": [{"planet": EGIDE, "index": 0, "mira": False, "items": [{"start": later, "hours": 24, "launched": False}]}]})
    summary_text = _run(game_client)
    assert _launched(game) == [] and "attend le départ" in summary_text  # aucune Fouille courte ne finirait avant
    assert any(abs(t - later) < 2 for t in _bot(game_client).excavator.event_wakes())


def test_touching_schedule_spans_are_merged():
    from app.excavation_strategy import _coalesce

    assert _coalesce([("01:00", "01:45"), ("01:45", "02:30"), ("04:00", "04:45")]) == [("01:00", "02:30"), ("04:00", "04:45")]
    assert _coalesce([("22:00", "23:00"), ("22:45", "00:15")]) == [("22:00", "00:15")]  # passe minuit : une seule plage


def test_move_refuses_night_overlap_and_event_end_without_changing_strategy():
    from datetime import datetime
    from app import excavation_strategy as st
    from app.planning import TIMEZONE

    start = int(datetime(2026, 12, 23, 8, tzinfo=TIMEZONE).timestamp())
    event = {"starts_at": start - 8 * 3600, "ends_at": start + 24 * 3600}
    items = [{"start": start, "hours": 3}, {"start": start + 6 * 3600, "hours": 3}]
    saved = {"lanes": [{"planet": "P", "index": 0, "mira": False, "items": items}]}
    for hours in (-4, 5, 23):
        with pytest.raises(ValueError):
            st.move(saved, event, "P", 0, start, start + hours * 3600, False, start - 86400, 3600)
    assert items[0]["start"] == start


def test_timeline_item_edits_preserve_other_times_and_empty_slot(game_client, monkeypatch):
    from datetime import datetime
    from app.planning import TIMEZONE

    start = int(datetime(2026, 12, 23, 8, tzinfo=TIMEZONE).timestamp())
    bot = _bot(game_client)
    _follow(bot.excavations, start - 8 * 3600, start + 2 * DAY)
    key = {"planet": "P", "index": 0}
    bot.excavations.set_strategy({"event_id": "ev1", "computed_at": 1, "lanes": [
        {**key, "mira": False, "items": [{"start": start, "hours": 3}]}]})
    with monkeypatch.context() as patch:
        patch.setattr(time, "time", lambda: start - 5 * 3600)
        base = "/api/excavations/event/strategy/"
        payload = {**key, "computed_at": 1, "revision": 1, "event_id": "ev1", "hours": 3}
        for invalid in (start + 3600, start - 3 * 3600, start + 2 * DAY):
            assert game_client.post(base + "add", json={**payload, "start": invalid}).status_code == 422
        assert game_client.post(base + "remove", json={**payload, "start": start}).status_code == 200
        assert game_client.post(base + "add", json={**payload, "start": start}).status_code == 409
        patch.setattr(time, "time", lambda: start)
        assert bot.excavator._hold_until(key, {}) == start + 2 * DAY


def test_specific_draft_night_and_margin_require_save(game_client, monkeypatch):
    from datetime import datetime
    from app.planning import TIMEZONE

    night = int(datetime(2026, 12, 24, 2, tzinfo=TIMEZONE).timestamp())
    now = night - 5 * 3600
    monkeypatch.setattr(time, "time", lambda: now)
    store = _bot(game_client).excavations
    _follow(store, night - DAY, night + 3 * 3600)
    key = {"planet": "P", "index": 0}
    store.set_strategy({"event_id": "ev1", "computed_at": 1, "lanes": [{**key, "mira": False, "items": []}]})
    op = {**key, "action": "add", "start": night, "hours": 3}
    draft = {"revision": 1, "computed_at": 1, "event_id": "ev1", "specific": True, "operations": [op]}
    url = "/api/excavations/event/strategy/draft"
    assert game_client.post(url, json={**draft, "specific": False}).status_code == 422
    assert game_client.post(url, json=draft).status_code == 200
    assert game_client.post(url, json={**draft, "operations": [op, op], "commit": True}).status_code == 422
    assert store.strategy()["lanes"][0]["items"] == []
    result = game_client.post(url, json={**draft, "commit": True})
    assert result.status_code == 200
    assert result.json()["schedule"]["enabled"]
    assert not result.json()["plan"]["needs_recalculation"]
    assert game_client.post(url, json={**draft, "commit": True}).status_code == 409
    now = night
    assert store.night_wait(key) == 0
    assert store.night_wait({**key, "index": 1}) > 0


def test_drop_later_excavation_after_earlier_anchor():
    from app.excavation_strategy import move

    start = 1800000000
    items = [{"start": start + n * 18000, "hours": 3} for n in range(3)]
    items[-1]["hours"] = 6
    strategy = {"delay_s": 600, "lanes": [{"planet": "P", "index": 0, "mira": False, "items": items}]}
    event = {"starts_at": start, "ends_at": start + 86400}
    updated = move(strategy, event, "P", 0, items[-1]["start"], start, True, start - 100, 0, True)
    result = updated["lanes"][0]["items"]
    assert [it["hours"] for it in result] == [3, 6, 3]
    assert [it["start"] for it in result] == [start, start + 11400, start + 33600]


def test_drop_finds_first_gap_and_preserves_occupied_slots():
    from app.excavation_strategy import move

    start = 1800000000
    lane = [{"start": start + h * 3600, "hours": 3} for h in (0, 4, 12)]
    saved = {"delay_s": 60, "lanes": [{"planet": "P", "index": 0, "mira": False, "items": lane}]}
    event = {"starts_at": start, "ends_at": start + 24 * 3600}
    def drop(t):
        return move(saved, event, "P", 0, lane[2]["start"], t, False, start - 60, 0, True, True)
    items = drop(start + 3600)["lanes"][0]["items"]
    assert items[:2] == lane[:2]
    assert items[2]["start"] == start + 7 * 3600 + 60
    with pytest.raises(ValueError, match="Aucun créneau"):
        drop(event["ends_at"] - 3600)
    assert lane[2]["start"] == start + 12 * 3600


def test_chain_closes_gap_after_mira_and_reflows_old_position():
    from app.excavation_strategy import chain_move

    start = 1800000000
    lane = [{"start": start + h * 3600, "hours": duration} for h, duration in [(0, 6), (9, 3), (16, 12)]]
    saved = {"delay_s": 60, "cut": 0.1, "lanes": [{"planet": "P", "index": 0, "mira": True, "items": lane}]}
    event = {"starts_at": start, "ends_at": start + 2 * DAY}
    def chain(position):
        result = chain_move(saved, event, "P", 0, lane[-1]["start"], position, start - 60, 0, True)
        return result["lanes"][0]["items"]
    assert chain(2)[2]["start"] == lane[1]["start"] + 3 * 3240 + 60
    result = chain(1)
    assert [it["hours"] for it in result] == [6, 12, 3]
    assert result[1]["start"] == start + 6 * 3240 + 60
    assert result[2]["start"] == result[1]["start"] + 12 * 3240 + 60


def test_event_return_rechecks_then_relaunches_outside_planning(game_client, game, monkeypatch):
    from unittest.mock import AsyncMock

    _scan(game_client)
    _set(game_client, duration=3, mira="", planets=[{"name": EGIDE, "copies": 1}], delay_min=5, delay_max=5)
    bot = _bot(game_client)
    store, scheduler = bot.excavations, bot.scheduler
    bot.planning.replace({"enabled": True, "days": {}, "offset_min": 0, "offset_max": 0})
    now = time.time()
    _follow(store, now - DAY, now + DAY)
    monkeypatch.setattr(bot.excavator, "_read_event", AsyncMock(return_value=None))
    monkeypatch.setattr(bot.supervisor, "_startup_reads", AsyncMock())
    monkeypatch.setattr(scheduler, "_on", True)
    scheduler.update("excavations", {"enabled": True, "ignore_planning": True})
    mission = {"planet": EGIDE, "slot": 0, "site": "M58 80 21", "duration": 3, "end": now + 7200, "ready": now + 7500}
    store.set_tracked([mission])
    feature = scheduler._features["excavations"]
    assert bot.planning_pause() and scheduler._due() is None
    assert _excavation_timer(game_client) > 7100
    store.set_tracked([{**mission, "end": now - 1, "ready": now + 299}])
    game.set_exc(active=[{"origin": EGIDE, "site": mission["site"], "hours": 3, "end_in": 4}])
    assert bot.planning_pause() is None and scheduler._due() == feature
    assert "hors planning" in bot.feature_pause("constructions")
    assert game_client.portal.call(scheduler.step)
    assert not _launched(game)
    updated, = store.tracked()
    assert 5 <= updated["ready"] - updated["end"] <= 10
    assert 0 < _excavation_timer(game_client) < 40
    assert bot.planning_pause() and scheduler._due() is None
    assert game_client.portal.call(bot.supervisor.ensure_ready)
    assert bot._page.url == "about:blank"
    game.set_exc(active=[])
    time.sleep(max(0, updated["ready"] - time.time()) + 0.1)
    assert bot.planning_pause() is None and scheduler._due() == feature
    assert game_client.portal.call(bot.supervisor.ensure_ready) is None
    assert "/game/" in bot._page.url
    assert game_client.portal.call(scheduler.step)
    assert len(_launched(game)) == 1, scheduler._runtime["excavations"].last_result
    assert bot.planning_pause() and scheduler._due() is None
    assert _excavation_timer(game_client) > 7200
    store.set_event_settings({"event_auto": False})
    assert 0 < _excavation_timer(game_client) <= store.get()["recheck_min"] * 60


def test_event_return_at_night_preserves_other_slots_and_incomplete_reads(game_client, monkeypatch):
    from datetime import datetime
    from app.excavator import sync_tracked
    from app.planning import TIMEZONE

    now = datetime(2026, 12, 24, 2, tzinfo=TIMEZONE).timestamp()
    store = _bot(game_client).excavations
    _follow(store, now - DAY, now + DAY)
    monkeypatch.setattr(time, "time", lambda: now)
    first = {"planet": EGIDE, "slot": 0, "site": "A", "duration": 3, "end": now, "ready": now + 600}
    second = {**first, "slot": 1, "site": "B", "end": now + 120}
    store.set_tracked([first, second])
    assert store.event_return_at(now) == now and store.night_wait() == 0
    store.returning_slots = {(EGIDE, 0)}
    assert store.night_wait({"planet": EGIDE, "index": 0}) == 0
    assert store.night_wait({"planet": EGIDE, "index": 1}) > 0
    pending = sync_tracked(store.tracked(), [], store.get(), now, complete=False, by_return=True)
    assert len(pending) == 2 and 5 <= pending[0]["ready"] - now <= 10
    assert pending[1]["ready"] == now + 120
    missions = [{"origin": EGIDE, "site": "A", "left": 35}, {"origin": EGIDE, "site": "B", "left": 110}]
    updated = sync_tracked(pending, missions, store.get(), now + 11, by_return=True)
    assert 5 <= updated[0]["ready"] - (now + 46) <= 10
    assert updated[1]["ready"] == now + 121
    assert store.event_return_at(now + DAY) is None


def _excavation_timer(client) -> float | None:
    items = client.get("/api/features").json()["features"]
    return next(item["next_in_s"] for item in items if item["id"] == "excavations")


def test_event_return_restores_normal_timer(game_client, monkeypatch):
    """Kael : réactiver la grille doit rendre le contrôle déjà dû, sans éteindre les Fouilles."""
    from datetime import datetime
    from app.planning import TIMEZONE

    bot = _bot(game_client)
    scheduler = bot.scheduler
    now = datetime(2026, 12, 23, 12, tzinfo=TIMEZONE).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(scheduler, "_clock", lambda: now - 1000)
    monkeypatch.setattr(scheduler, "_on", True)
    _follow(bot.excavations, now - 3600, now + 600)
    bot.excavations.set_tracked([{"planet": EGIDE, "slot": 0, "site": "A", "duration": 3,
                                  "end": now + 3600, "ready": now + 3900}])
    scheduler.update("excavations", {"enabled": True})
    assert scheduler._due() is None
    assert _excavation_timer(game_client) == 3600
    schedule = {"enabled": True, "days": ALL_DAY, "offset_min": 0, "offset_max": 0}
    assert game_client.put("/api/excavations/event", json={"schedule": schedule}).is_success
    assert scheduler._due() == scheduler._features["excavations"]
    assert _excavation_timer(game_client) == 0

    # Un contrôle futur conserve le temps déjà écoulé même si l'évènement se termine sans clic.
    scheduler._runtime["excavations"].next_at = scheduler._clock() + 900
    schedule["enabled"] = False
    assert game_client.put("/api/excavations/event", json={"schedule": schedule}).is_success
    assert scheduler._due() is None
    assert _excavation_timer(game_client) == 3600
    now += 600
    assert scheduler._due() is None
    assert _excavation_timer(game_client) == 300
    now += 300
    assert scheduler._due() == scheduler._features["excavations"]

"""Recyclage après combat : détection des attaques dans les Capteurs (les vôtres, ou celles contre vous), suivi, envoi des recycleurs X secondes
après le combat dans le faux jeu (Capteurs et page Recyclage, structures relevées sur le vrai jeu ; la carte d'une attaque est une hypothèse)."""

import time

import pytest

from app import combat_recycle_pass
from app.combat_recycle import (CombatRecycleError, CombatRecycleStore, combats_from_fleets, merge_jobs, recent_targets, validate)

EGIDE, CONCORDE, STRATE = "6-79-Egide", "8-50-Concorde", "9-169-Strate"
OWN = {"M69 38 06": EGIDE, "Z25 95 16": CONCORDE, "R59 75 43": STRATE}
DEBRIS = "K10 20 30"
I, II = "Recycleur I", "Recycleur II"
SETTINGS = {"delay_s": 30, "solo": True, "defense": True, "scan_minutes": 3}


def _fleet(kind, start, end, arrival, text=""):
    return {"kind": kind, "key": f"{kind}|{start}|{end}", "arrival_at": arrival, "text": text, "origin": {"name": "A", "coords": start},
            "destination": {"name": "B", "coords": end}}


# ------------------------------------------------------------------ réglages
def test_the_settings_have_safe_defaults_and_refuse_bad_values():
    assert validate({}) == SETTINGS and validate({"delay_s": 0, "scan_minutes": 60})["scan_minutes"] == 60
    for bad in ({"delay_s": -1}, {"delay_s": 3601}, {"delay_s": 1.5}, {"delay_s": True}, {"scan_minutes": 0}, {"scan_minutes": 61}, {"solo": "oui"}, {"defense": 1}):
        with pytest.raises(CombatRecycleError):
            validate(bad)
    with pytest.raises(CombatRecycleError):
        validate("x")


# ------------------------------------------------------------------ détection
def test_an_attack_leaving_one_of_your_planets_is_a_solo_combat_on_the_target_address():
    [combat] = combats_from_fleets([_fleet("Attaque", "M69 38 06", DEBRIS, 1000.0)], OWN)
    assert (combat["mode"], combat["target"], combat["source"], combat["combat_at"]) == ("solo", DEBRIS, EGIDE, 1000.0)


def test_an_attack_arriving_on_one_of_your_planets_is_a_defence_combat_on_your_planet():
    [combat] = combats_from_fleets([_fleet("Attaque", DEBRIS, "Z25 95 16", 2000.0)], OWN)
    assert (combat["mode"], combat["target"], combat["source"]) == ("defense", "Z25 95 16", CONCORDE)


def test_what_is_not_a_combat_to_come_is_ignored():
    fleets = [_fleet("Transport", "M69 38 06", DEBRIS, 1000.0), _fleet("Espionnage", DEBRIS, "Z25 95 16", 1000.0),
              _fleet("Attaque groupée", "M69 38 06", DEBRIS, 1000.0), _fleet("Attaque", "M69 38 06", DEBRIS, None),
              _fleet("Attaque (retour)", DEBRIS, "Z25 95 16", 1000.0), _fleet("Attaque", "M69 38 06", "Z25 95 16", 1000.0),
              _fleet("Attaque", "A01 01 01", "B02 02 02", 1000.0)]
    assert combats_from_fleets(fleets, OWN) == []


def test_a_fleet_coming_back_from_your_own_recent_attack_is_not_taken_for_an_attack_against_you():
    back = _fleet("Attaque", DEBRIS, "M69 38 06", 5000.0)
    assert len(combats_from_fleets([back], OWN)) == 1  # sans mémoire, elle ressemble à une attaque subie
    assert combats_from_fleets([back], OWN, recent_targets([{"mode": "solo", "target": DEBRIS, "combat_at": 4000.0}], 5000.0)) == []


# ------------------------------------------------------------------ suivi
def _combat(mode="solo", at=1000.0, key="k"):
    return {"mode": mode, "key": key, "target": DEBRIS, "source": EGIDE, "combat_at": at, "from": "A", "to": "B"}


def test_a_new_combat_is_followed_with_its_departure_and_only_when_its_case_is_watched():
    jobs, notes = merge_jobs([], [_combat()], SETTINGS, 900.0)
    assert len(jobs) == 1 and jobs[0]["depart_at"] == 1030.0 and jobs[0]["state"] == "" and "programmé 30 s après" in notes[0]
    assert merge_jobs([], [_combat()], {**SETTINGS, "solo": False}, 900.0)[0] == []
    assert merge_jobs([], [_combat("defense")], {**SETTINGS, "defense": False}, 900.0)[0] == []
    assert merge_jobs([], [_combat(at=100.0)], SETTINGS, 900.0)[0] == []  # départ déjà passé depuis longtemps


def test_the_same_combat_read_again_is_not_duplicated_and_follows_a_moved_time():
    jobs, _ = merge_jobs([], [_combat(at=1000.0)], SETTINGS, 900.0)
    again, notes = merge_jobs(jobs, [_combat(at=1004.0)], SETTINGS, 910.0)
    assert len(again) == 1 and again[0]["combat_at"] == 1004.0 and again[0]["depart_at"] == 1034.0 and notes == []
    done = [{**again[0], "state": "sent"}]
    assert merge_jobs(done, [_combat(at=1500.0)], SETTINGS, 920.0)[0][0]["combat_at"] == 1004.0  # un combat traité n'est plus touché


def test_a_waiting_combat_that_disappears_before_its_time_is_dropped_but_not_one_that_just_happened():
    jobs, _ = merge_jobs([], [_combat(at=1000.0)], SETTINGS, 900.0)
    gone, notes = merge_jobs(jobs, [], SETTINGS, 920.0)
    assert gone == [] and "n'est plus affichée" in notes[0]
    assert len(merge_jobs(jobs, [], SETTINGS, 990.0)[0]) == 1  # à 10 s de l'heure : résolu, pas rappelé


def test_the_store_keeps_settings_and_follow_up_between_restarts_and_cancel_keeps_the_track(tmp_path):
    store = CombatRecycleStore(str(tmp_path))
    store.replace({"delay_s": 12, "defense": False})
    jobs, _ = merge_jobs([], [_combat(at=time.time() + 100)], store.get(), time.time())
    store.set_state(jobs=jobs)
    assert CombatRecycleStore(str(tmp_path)).get()["delay_s"] == 12 and len(CombatRecycleStore(str(tmp_path)).pending()) == 1
    assert store.cancel_pending() == 1 and store.pending() == [] and store.state()["jobs"][0]["note"] == "annulé par vous"
    assert store.cancel_pending() == 0


# ------------------------------------------------------------------ dans le faux jeu
def _bot(client):
    return client.app.state.bot


def _movement(kind, start, end, in_s):
    place = lambda coords: {"planet": "Lieu", "coords": coords, "player": "Joueur"}  # noqa: E731
    return {"type": kind, "arrival": "12:00:00", "countdown": "00:10:00", "end": time.time() + in_s, "no_recall": True,
            "origin": place(start), "destination": place(end)}


def _prepare(client, game, kind="Attaque", start="M69 38 06", end=DEBRIS, in_s=300, delay=30, recyclers=None, debris_delay_s=-1000, **settings):
    """Planètes scannées, fonctionnalité activée, un combat dans `in_s` secondes, débris déjà là (ou `debris_delay_s` après)."""
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3
    assert client.put("/api/features/combat_recycle", json={"enabled": True}).status_code == 200
    assert client.put("/api/combat-recycle", json={**SETTINGS, "delay_s": delay, **settings}).status_code == 200
    game.set_movements([_movement(kind, start, end, in_s)])
    game.set_foundry(ops=[{"target": "Débris", "address": end, "in_s": in_s}], debris_delay_s=debris_delay_s, recyclers=recyclers or {EGIDE: {I: 5, II: 2}, CONCORDE: {I: 4}, STRATE: {}})
    return _bot(client)


def _sent(game):
    return sorted((a["planet"], a["address"], a["unit"], a["count"]) for a in game.actions() if a["kind"] == "recycle")


def test_reading_the_sensors_follows_your_attack_with_the_departure_x_seconds_after_the_combat(game_client, game):
    bot = _prepare(game_client, game, in_s=300, delay=45)
    now = time.time()
    assert "1 combat(s) à venir, 1 recyclage(s) en attente" in game_client.portal.call(bot.combat_recycle.detect)
    [job] = bot.combat_recycle_store.pending()
    assert (job["mode"], job["source"], job["target"]) == ("solo", EGIDE, DEBRIS) and abs(job["combat_at"] - (now + 300)) < 8
    assert job["depart_at"] == pytest.approx(job["combat_at"] + 45)
    last = bot.combat_recycle_store.state()["last_scan_at"]
    assert bot.combat_recycle.next_due() == pytest.approx(last + 180, abs=0.01)  # prochain départ trop loin : la prochaine lecture passe d'abord
    bot.combat_recycle_store.update_job(job["id"], depart_at=time.time() + 100)
    assert bot.combat_recycle.next_due() == pytest.approx(time.time() + 100 - combat_recycle_pass.PREP_LEAD_SECONDS, abs=1.0)  # puis la préparation
    assert _sent(game) == []  # lecture seule


def test_reading_without_scanned_planets_says_why(game_client, game):
    bot = _bot(game_client)
    message = game_client.portal.call(bot.combat_recycle.scan_now)
    assert "planètes pas encore scannées" in message


def test_all_the_recyclers_of_the_launch_planet_leave_on_the_debris_x_seconds_after_your_attack(game_client, game):
    bot = _prepare(game_client, game, in_s=6, delay=3)
    result = game_client.portal.call(bot.combat_recycle.run_pass)
    assert "envoyé" in result, result
    assert _sent(game) == [(EGIDE, DEBRIS, I, 5), (EGIDE, DEBRIS, II, 2)]  # tout le stock d'Égide, rien des autres planètes
    [job] = bot.combat_recycle_store.state()["jobs"]
    assert job["state"] == "sent" and job["counts"] == {I: 5, II: 2}
    assert job["sent_at"] >= job["combat_at"] + 3 - 0.5  # pas avant combat + X


def test_an_attack_against_you_sends_the_recyclers_of_the_attacked_planet_on_that_planet(game_client, game):
    bot = _prepare(game_client, game, start=DEBRIS, end="Z25 95 16", in_s=6, delay=2)
    assert "envoyé" in game_client.portal.call(bot.combat_recycle.run_pass)
    assert _sent(game) == [(CONCORDE, "Z25 95 16", I, 4)]
    assert bot.combat_recycle_store.state()["jobs"][0]["mode"] == "defense"


def test_a_case_you_do_not_watch_sends_nothing(game_client, game):
    bot = _prepare(game_client, game, start=DEBRIS, end="Z25 95 16", in_s=6, delay=2, defense=False)
    assert "1 combat(s) à venir, 0 recyclage(s) en attente" in game_client.portal.call(bot.combat_recycle.run_pass)
    assert bot.combat_recycle_store.state()["jobs"] == [] and _sent(game) == []


def test_without_recyclers_on_the_planet_the_combat_is_skipped_and_said(game_client, game):
    bot = _prepare(game_client, game, in_s=6, delay=2, recyclers={EGIDE: {}, CONCORDE: {I: 4}, STRATE: {}})
    game_client.portal.call(bot.combat_recycle.run_pass)
    [job] = bot.combat_recycle_store.state()["jobs"]
    assert job["state"] == "skipped" and "aucun recycleur" in job["note"] and _sent(game) == []


def test_when_the_game_never_accepts_the_debris_field_nothing_is_sent_and_the_game_message_is_in_the_journal(game_client, game, monkeypatch):
    monkeypatch.setattr(combat_recycle_pass, "DEBRIS_WAIT_SECONDS", 3.0)
    monkeypatch.setattr(combat_recycle_pass, "RETYPE_SECONDS", 0.5)
    bot = _prepare(game_client, game, in_s=3, delay=1, debris_delay_s=600)
    game_client.portal.call(bot.combat_recycle.run_pass)
    [job] = bot.combat_recycle_store.state()["jobs"]
    assert job["state"] == "failed" and "pas de champ de débris" in job["note"] and "Impossible de vérifier la destination" in job["note"]
    assert _sent(game) == []
    logs = [e["msg"] for e in game_client.get("/api/status?limit=60").json()["logs"]]
    assert any("Recyclage de combat" in line and "pas de champ de débris" in line for line in logs), logs


def test_a_combat_whose_time_is_long_gone_is_closed_without_sending(game_client, game):
    bot = _prepare(game_client, game, in_s=300)
    game_client.portal.call(bot.combat_recycle.detect)
    [job] = bot.combat_recycle_store.state()["jobs"]
    bot.combat_recycle_store.update_job(job["id"], depart_at=time.time() - combat_recycle_pass.LATE_LIMIT_SECONDS - 5)
    assert "trop tard" in game_client.portal.call(bot.combat_recycle.run_pass)
    assert bot.combat_recycle_store.state()["jobs"][0]["state"] == "skipped" and _sent(game) == []


def test_a_pass_far_from_the_departure_only_reads_and_a_combat_is_not_sent_twice(game_client, game):
    bot = _prepare(game_client, game, in_s=6, delay=2)
    game_client.portal.call(bot.combat_recycle.run_pass)
    game.set_foundry(recyclers={EGIDE: {I: 5, II: 2}, CONCORDE: {}, STRATE: {}})  # le stock est revenu : un second envoi serait possible
    bot.combat_recycle_store.set_state(last_scan_at=0)
    game_client.portal.call(bot.combat_recycle.run_pass)
    assert len(_sent(game)) == 2  # un seul envoi (deux lignes : Recycleur I et II)


def test_manual_control_interrupts_the_pass_and_it_comes_back_later(game_client, game):
    bot = _prepare(game_client, game, in_s=6, delay=2)
    bot._manual = True
    result = game_client.portal.call(bot.combat_recycle.run_pass)
    assert "interrompu" in result and "nouvel essai" in result
    assert bot.combat_recycle.next_due() <= time.time() + 31 and _sent(game) == []
    bot._manual = False
    assert "envoyé" in game_client.portal.call(bot.combat_recycle.run_pass)


# ------------------------------------------------------------------ API et fonctionnalité
def test_the_api_saves_the_settings_refuses_bad_ones_reads_the_sensors_and_cancels(game_client, game):
    assert game_client.get("/api/combat-recycle").json()["settings"] == SETTINGS
    body = game_client.put("/api/combat-recycle", json={"delay_s": 20, "solo": True, "defense": False, "scan_minutes": 5}).json()
    assert body["settings"] == {"delay_s": 20, "solo": True, "defense": False, "scan_minutes": 5}
    assert game_client.put("/api/combat-recycle", json={"delay_s": 4000, "solo": True, "defense": True, "scan_minutes": 5}).status_code == 422
    assert game_client.put("/api/combat-recycle", json={"delay_s": 20, "solo": True, "defense": True, "scan_minutes": 0}).status_code == 422
    _prepare(game_client, game, in_s=300)
    body = game_client.post("/api/combat-recycle/scan").json()
    assert "1 recyclage(s) en attente" in body["message"] and body["jobs"][0]["target"] == DEBRIS and body["enabled"]
    body = game_client.delete("/api/combat-recycle/pending").json()
    assert "1 recyclage(s) en attente annulé(s)" in body["message"] and body["jobs"][0]["state"] == "skipped"
    assert game_client.delete("/api/combat-recycle/pending").json()["message"] == "Aucun recyclage en attente."


def test_combat_recycling_is_an_urgent_self_timed_feature_with_its_own_tab(game_client):
    features = {f["id"]: f for f in game_client.get("/api/features").json()["features"]}
    assert features["combat_recycle"]["self_timed"] and features["combat_recycle"]["label"] == "Recyclage après combat"
    from app.features import FEATURES
    assert next(f for f in FEATURES if f.id == "combat_recycle").urgent


def test_group_recycling_from_chosen_planet_without_personal_fleet(game_client, game) -> None:
    bot = _prepare(game_client, game, in_s=12, delay=1, debris_delay_s=0)
    game.set_movements([])
    api = "/api/combat-recycle/groups"
    choices = game_client.post(api + "/scan").json()["groups"]
    assert len(choices) == 1 and not bot.combat_recycle_store.pending()
    body = {"choice_id": choices[0]["id"], "coords": "Z25 95 16"}
    assert game_client.post(api, json={**body, "coords": "X00 00 00"}).status_code == 422
    assert game_client.post(api, json=body).status_code == 200
    assert game_client.post(api, json=body).status_code == 422
    assert not _sent(game)
    result = game_client.portal.call(bot.combat_recycle.run_pass)
    assert "envoyé" in result, result
    [job] = bot.combat_recycle_store.state()["jobs"]
    assert job["mode"] == "group" and job["sent_at"] >= job["combat_at"] + 1
    assert _sent(game) == [(CONCORDE, DEBRIS, I, 4)]


def test_group_recycling_follows_impact_and_ignores_duplicate_sensor_card(game_client, game) -> None:
    bot = _prepare(game_client, game, in_s=300)
    api = "/api/combat-recycle/groups"
    [choice] = game_client.post(api + "/scan").json()["groups"]
    body = {"choice_id": choice["id"], "coords": "Z25 95 16"}
    assert game_client.post(api, json=body).status_code == 200
    game.set_foundry(ops=[{"target": "Débris", "address": DEBRIS, "in_s": 380}])
    game_client.portal.call(bot.combat_recycle.detect)
    [job] = bot.combat_recycle_store.pending()
    assert job["mode"] == "group" and job["combat_at"] > choice["combat_at"] + 70
    assert job["depart_at"] == job["combat_at"] + 30
    game.set_foundry(ops=[{"target": "Fonderie de Test", "address": DEBRIS, "in_s": 380}])
    assert game_client.post(api + "/scan").json()["groups"] == []
    assert not bot.combat_recycle_store.pending() and not _sent(game)


def test_group_recycling_rechecks_before_preparation(game_client, game) -> None:
    bot = _prepare(game_client, game, in_s=35, delay=1)
    game.set_movements([])
    api = "/api/combat-recycle/groups"
    [choice] = game_client.post(api + "/scan").json()["groups"]
    body = {"choice_id": choice["id"], "coords": "Z25 95 16"}
    assert game_client.post(api, json=body).status_code == 200
    store = bot.combat_recycle_store
    store.set_state(last_scan_at=time.time())
    store.update_job(choice["id"], seen_at=time.time() - 15)
    game.set_foundry(ops=[{"target": "Fonderie de Test", "address": DEBRIS, "in_s": 35}])
    game_client.portal.call(bot.combat_recycle.run_pass)
    [job] = store.state()["jobs"]
    assert job["state"] == "skipped" and "introuvable" in job["note"]
    assert not _sent(game)

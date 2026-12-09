"""Fonderie : lecture des textes du jeu, réglage, reconnaissance de l'attaque groupée, scan des recycleurs et envoi à l'heure dite
(impact + délai) dans le faux jeu (carte « Attaque groupée » d'Opérations et page Recyclage, relevées sur Kael le 08/12/2026)."""

import time

import pytest

from app import foundry_pass
from app.foundry import (FoundryError, FoundryStore, build_operation, clamp_to_stock, clean_counts, depart_time, engagement_epoch, is_foundry,
                         normalize_address, parse_address, parse_countdown, pick_foundry, plan_sentence, validate)

CONCORDE, EGIDE, STRATE = "8-50-Concorde", "6-79-Egide", "9-169-Strate"
FOUNDRY = {"target": "Fonderie de FROZEN", "address": "B18 55 83"}
I, II = "Recycleur I", "Recycleur II"


# ------------------------------------------------------------------ textes et réglages
def test_countdown_and_address_are_read_like_the_game_writes_them():
    assert parse_countdown("84:36") == 84 * 60 + 36  # minutes:secondes, au-delà d'une heure (relevé réel)
    assert parse_countdown("01:12:34") == 3600 + 12 * 60 + 34
    assert parse_countdown("bientôt") is None and parse_countdown(None) is None
    assert parse_address(" B18 55 83") == "B18 55 83" and parse_address("rien") is None
    assert is_foundry("Fonderie de FROZEN") and not is_foundry("Planète de Nchev")


def test_the_iso_time_wins_when_it_agrees_with_the_countdown_and_the_countdown_wins_when_the_clock_is_off():
    assert engagement_epoch("2026-12-08T22:55:07+00:00", "10:00", 1796770507 - 600) == (1796770507, "")
    at, note = engagement_epoch("2026-12-08T22:55:07Z", "10:00", 100.0)  # horloge du conteneur loin du jeu
    assert at == 700.0 and "décalée" in note
    assert engagement_epoch(None, "00:30", 100.0) == (130.0, "") and engagement_epoch("n'importe quoi", None, 1.0) == (None, "")


def test_the_delay_is_an_integer_number_of_seconds_between_0_and_one_hour():
    assert validate({"delay_s": 45}) == {"delay_s": 45, "target": ""} and validate({}) == {"delay_s": 30, "target": ""}
    for bad in (-1, 3601, 1.5, "30", True):
        with pytest.raises(FoundryError):
            validate({"delay_s": bad})


def test_the_target_is_typed_by_the_player_in_any_spacing_and_refused_when_it_is_not_an_address():
    assert normalize_address("b185583") == "B18 55 83" and normalize_address(" B18  55 83 ") == "B18 55 83" and normalize_address("B18 55") is None
    assert validate({"target": "b185583"})["target"] == "B18 55 83" and validate({"target": "  "})["target"] == ""
    for bad in ("Fonderie", "B18 55", "18 55 83", 12):
        with pytest.raises(FoundryError):
            validate({"target": bad})


def test_the_departure_is_the_wanted_arrival_minus_the_trip_and_unknown_without_a_trip():
    assert depart_time(1000.0, 250) == 750.0 and depart_time(1000.0, None) is None and depart_time(1000.0, 0) is None
    sentence = plan_sentence([{"name": "A", "depart_at": 750.0, "travel_s": 250, "status": ""}, {"name": "B", "depart_at": None, "status": ""},
                              {"name": "C", "status": "skipped", "note": "plus de recycleurs"}], 1000.0, lambda ts: f"@{int(ts)}")
    assert "Arrivée voulue à @1000" in sentence and "A part à @750 (trajet 4 min 10 s)" in sentence
    assert "B : trajet connu seulement après l'impact" in sentence and "C : plus de recycleurs" in sentence


def test_a_card_with_no_address_or_no_time_is_not_an_operation():
    assert build_operation({"address": "", "countdown": "10:00", "iso": ""}, 0.0) is None
    assert build_operation({"address": "B18 55 83", "countdown": "", "iso": ""}, 0.0) is None
    op = build_operation({**FOUNDRY, "address": "  B18 55 83", "countdown": "10:00", "resolving": False}, 100.0)
    assert op["engagement_at"] == 700.0 and op["target"] == "Fonderie de FROZEN"


def test_only_the_next_foundry_attack_still_to_come_is_kept():
    ops = [{"target": "Planète de X", "engagement_at": 150, "resolving": False}, {"target": "Fonderie de A", "engagement_at": 90, "resolving": False},
           {"target": "Fonderie de B", "engagement_at": 400, "resolving": False}, {"target": "Fonderie de C", "engagement_at": 300, "resolving": True},
           {"target": "Fonderie de D", "engagement_at": 200, "resolving": False}]
    chosen, total = pick_foundry(ops, 100)
    assert chosen["target"] == "Fonderie de D" and total == 4  # A est déjà engagée, C en résolution, la planète n'est pas une Fonderie


def test_counts_are_limited_to_the_two_recyclers_and_to_the_stock():
    assert clean_counts({I: 3, II: 0, "Chasseur": 5}) == {I: 3} and clean_counts({I: True, II: "4"}) == {} and clean_counts(None) == {}
    assert clamp_to_stock({I: 5, II: 2}, {I: 3}) == {I: 3}


def test_the_store_keeps_its_state_between_restarts_and_the_selection_follows_the_scan(tmp_path):
    store = FoundryStore(str(tmp_path))
    store.replace({"delay_s": 12})
    store.set_state(scan={"read_at": 1.0, "planets": [{"name": "A", "stocks": {I: 5, II: 0}}]})
    assert store.set_selection({"A": {I: 2, II: 0}, "B": {I: 9}}) == {"A": {I: 2}}  # planète inconnue et zéro écartés
    store.arm({"engagement_at": 1000.0, "target": "Fonderie de X", "address": "B18 55 83"}, [{"name": "A", "counts": {I: 2}, "status": ""}],
              store.get(), 5.0)
    again = FoundryStore(str(tmp_path))
    assert again.get() == {"delay_s": 12, "target": ""} and again.state()["selection"] == {"A": {I: 2}} and again.state()["armed"]["arrive_at"] == 1012.0


# ------------------------------------------------------------------ dans le faux jeu
def _bot(client):
    return client.app.state.bot


def _prepare(client, game, in_s=300, delay=30, recyclers=None, **more):
    """Attaque groupée sur une Fonderie dans `in_s` secondes ; planètes scannées ; fonctionnalité activée ; cible saisie."""
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3
    assert client.put("/api/features/foundry", json={"enabled": True}).status_code == 200
    assert client.put("/api/foundry", json={"delay_s": delay, "target": "B18 55 83"}).status_code == 200
    game.set_foundry(ops=[{**FOUNDRY, "in_s": in_s}], recyclers=recyclers or {EGIDE: {I: 6, II: 3}, CONCORDE: {I: 4}, STRATE: {}}, **more)


def _sent(game):
    return [(a["planet"], a["address"], a["unit"], a["count"]) for a in game.actions() if a["kind"] == "recycle"]


def _ready(client, game, selection, in_s, delay=30, travel=None, debris_delay_s=-1000, arm=True, recyclers=None):
    """Scan fait, puis impact dans `in_s` secondes (fixé APRÈS le scan, qui prend plusieurs secondes), reconnu, choisi, programmé.
    `debris_delay_s` négatif : les débris existent déjà, le trajet est lisible dès la programmation."""
    _prepare(client, game, in_s=300, delay=delay, recyclers=recyclers)
    bot = _bot(client)
    assert "planète(s) avec des recycleurs" in client.portal.call(bot.foundry.scan)
    game.set_foundry(ops=[{**FOUNDRY, "in_s": in_s}], debris_delay_s=debris_delay_s, travel=travel or {EGIDE: 20, CONCORDE: 10})
    assert "impact à" in client.portal.call(bot.foundry.recognize)
    bot.foundry_store.set_selection(selection)
    if arm:
        assert "Envoi programmé" in client.portal.call(bot.foundry.arm)
    return bot


def test_recognition_reads_the_foundry_card_with_its_address_and_impact_time(game_client, game):
    _prepare(game_client, game, in_s=300)
    now = time.time()
    message = game_client.portal.call(_bot(game_client).foundry.recognize)
    op = _bot(game_client).foundry_store.state()["operation"]
    assert op["target"] == "Fonderie de FROZEN" and op["address"] == "B18 55 83" and abs(op["engagement_at"] - (now + 300)) < 5
    assert "B18 55 83" in message and not op["resolving"] and "Attention" not in message  # cible saisie = adresse de l'attaque


def test_recognition_warns_when_the_typed_target_is_not_the_address_of_the_attack(game_client, game):
    _prepare(game_client, game, in_s=300)
    game_client.put("/api/foundry", json={"delay_s": 30, "target": "C01 02 03"})
    message = game_client.portal.call(_bot(game_client).foundry.recognize)
    assert "votre cible (C01 02 03)" in message and "B18 55 83" in message
    assert _bot(game_client).foundry_store.get()["target"] == "C01 02 03"  # rien n'est changé


def test_recognition_says_what_it_sees_when_there_is_nothing_to_program(game_client, game):
    bot = _bot(game_client)
    assert "Aucune attaque groupée" in game_client.portal.call(bot.foundry.recognize)
    game.set_foundry(ops=[{"target": "Planète de Nchev", "address": "A01 02 03", "in_s": 300}])
    assert "aucune sur une Fonderie" in game_client.portal.call(bot.foundry.recognize)
    game.set_foundry(ops=[{**FOUNDRY, "in_s": 300, "resolving": True}])
    assert "déjà engagée" in game_client.portal.call(bot.foundry.recognize)
    assert bot.foundry_store.state()["operation"] is None


def test_the_scan_lists_only_the_planets_that_have_recyclers_and_the_selection_is_cut_to_the_stock(game_client, game):
    _prepare(game_client, game, in_s=300)
    bot = _bot(game_client)
    assert "planète(s) avec des recycleurs" in game_client.portal.call(bot.foundry.scan)
    scan = bot.foundry_store.state()["scan"]
    assert {p["name"]: p["stocks"] for p in scan["planets"]} == {CONCORDE: {I: 4, II: 0}, EGIDE: {I: 6, II: 3}}  # Strate n'en a pas
    bot.foundry_store.set_selection({EGIDE: {I: 6}})
    game.set_foundry(recyclers={EGIDE: {I: 2}, CONCORDE: {}, STRATE: {}})  # le stock a baissé entre-temps
    game_client.portal.call(bot.foundry.scan)
    assert bot.foundry_store.state()["selection"] == {EGIDE: {I: 2}}


def test_programming_needs_the_switch_a_target_a_recognised_attack_and_a_choice_of_recyclers(game_client, game):
    bot = _bot(game_client)
    arm = lambda: game_client.portal.call(bot.foundry.arm)  # noqa: E731
    assert "désactivée" in arm()
    _prepare(game_client, game, in_s=300)
    game_client.put("/api/foundry", json={"delay_s": 30, "target": ""})
    assert "coordonnées de la cible" in arm()
    game_client.put("/api/foundry", json={"delay_s": 30, "target": "B18 55 83"})
    assert "Reconnaissez d'abord" in arm()
    game_client.portal.call(bot.foundry.scan)
    game_client.portal.call(bot.foundry.recognize)
    assert "Choisissez d'abord" in arm()


def test_the_plan_gives_each_planet_its_own_departure_time_wanted_arrival_minus_its_trip(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 2}, CONCORDE: {I: 3}}, in_s=300, delay=30, travel={EGIDE: 100, CONCORDE: 40})
    armed = bot.foundry_store.state()["armed"]
    impact = armed["operation"]["engagement_at"]
    assert armed["target"] == "B18 55 83" and armed["arrive_at"] == impact + 30
    by_name = {p["name"]: p for p in armed["planets"]}
    assert [p["name"] for p in armed["planets"]] == [CONCORDE, EGIDE]  # ordre du scan
    assert by_name[EGIDE]["travel_s"] == 100 and abs(by_name[EGIDE]["depart_at"] - (impact + 30 - 100)) < 1
    assert by_name[CONCORDE]["travel_s"] == 40 and abs(by_name[CONCORDE]["depart_at"] - (impact + 30 - 40)) < 1
    assert bot.foundry.next_due() == pytest.approx(by_name[EGIDE]["depart_at"] - foundry_pass.PREP_LEAD_SECONDS, abs=0.01)  # la plus lointaine d'abord
    payload = game_client.get("/api/foundry").json()
    assert payload["armed"]["planets"][0]["depart_at"] and "part à" in game_client.post("/api/foundry/arm").json()["message"]


def test_a_trip_that_the_game_does_not_show_before_the_impact_is_said_and_measured_after(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 2}}, in_s=300, delay=30, debris_delay_s=0)  # le jeu refuse la cible avant l'impact
    planet = bot.foundry_store.state()["armed"]["planets"][0]
    assert planet["travel_s"] is None and planet["depart_at"] is None and "illisible" in planet["note"]
    assert bot.foundry.next_due() == pytest.approx(bot.foundry_store.state()["armed"]["operation"]["engagement_at"] - foundry_pass.PREP_LEAD_SECONDS, abs=0.01)


def test_the_flotilla_arrives_at_impact_plus_delay_not_when_it_leaves(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 5, II: 1}}, in_s=45, delay=20, travel={EGIDE: 25})  # départ à impact − 5 s
    armed = bot.foundry_store.state()["armed"]
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    sent = [a for a in game.actions() if a["kind"] == "recycle"]
    assert sorted((a["planet"], a["unit"], a["count"], a["address"]) for a in sent) == [(EGIDE, I, 5, "B18 55 83"), (EGIDE, II, 1, "B18 55 83")]
    for action in sent:
        assert action["at"] + action["travel_s"] == pytest.approx(armed["arrive_at"], abs=2.0)  # arrivée à impact + 20 s
    done = bot.foundry_store.state()["result"]
    assert abs(done["planets"][0]["gap_s"]) < 2.0 and done["planets"][0]["arrive_text"]


def test_planets_leave_in_the_order_of_their_departure_time_and_each_one_arrives_on_time(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 3}, CONCORDE: {I: 2}}, in_s=55, delay=25, travel={EGIDE: 30, CONCORDE: 12})
    armed = bot.foundry_store.state()["armed"]
    assert game_client.portal.call(bot.foundry.run_pass) == "2 planète(s) sur 2 envoyée(s)"
    actions = sorted((a for a in game.actions() if a["kind"] == "recycle"), key=lambda a: a["at"])
    assert [a["planet"] for a in actions] == [EGIDE, CONCORDE]  # la plus lointaine d'abord, bien que Concorde soit première au scan
    assert all(a["at"] + a["travel_s"] == pytest.approx(armed["arrive_at"], abs=2.0) for a in actions)


def test_after_the_impact_the_trip_is_measured_and_the_flotilla_leaves_at_arrival_minus_trip(game_client, game, monkeypatch):
    monkeypatch.setattr(foundry_pass, "RETYPE_SECONDS", 0.5)
    bot = _ready(game_client, game, {EGIDE: {I: 3}}, in_s=40, delay=25, travel={EGIDE: 10}, debris_delay_s=2)  # cible acceptée 2 s après l'impact
    armed = bot.foundry_store.state()["armed"]
    assert armed["planets"][0]["travel_s"] is None
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    action = next(a for a in game.actions() if a["kind"] == "recycle")
    assert action["at"] >= armed["operation"]["engagement_at"] + 2 - 0.2  # pas avant les débris
    assert action["at"] + action["travel_s"] == pytest.approx(armed["arrive_at"], abs=2.5)


def test_a_planet_too_far_to_arrive_in_time_leaves_at_once_and_the_late_arrival_is_written(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 2}}, in_s=30, delay=5, travel={EGIDE: 60})  # il aurait fallu partir 25 s avant l'impact
    armed = bot.foundry_store.state()["armed"]
    assert armed["planets"][0]["depart_at"] < time.time() + 30  # le plan le montre : départ avant l'impact, déjà impossible à tenir
    game.set_foundry(ops=[{**FOUNDRY, "in_s": 1}])  # l'impact est arrivé entre-temps
    bot.foundry_store.set_state(armed={**armed, "planets": [{**armed["planets"][0], "depart_at": time.time() - 40}]})
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    assert bot.foundry_store.state()["result"]["planets"][0]["gap_s"] > 20  # l'arrivée est en retard, et on le sait
    logs = [e["msg"] for e in game_client.get("/api/status?limit=60").json()["logs"]]
    assert any("arrivée +" in line for line in logs), logs


def test_a_target_the_game_never_accepts_sends_nothing_and_the_reason_is_in_the_journal(game_client, game, monkeypatch):
    monkeypatch.setattr(foundry_pass, "TRAVEL_GRACE_SECONDS", 3.0)
    monkeypatch.setattr(foundry_pass, "RETYPE_SECONDS", 0.5)
    bot = _ready(game_client, game, {EGIDE: {I: 3}}, in_s=12, delay=0, debris_delay_s=600)  # jamais de débris pendant le test
    assert game_client.portal.call(bot.foundry.run_pass) == "0 planète(s) sur 1 envoyée(s)"
    assert _sent(game) == []
    result = bot.foundry_store.state()["result"]
    assert result["planets"][0]["status"] == "failed" and "trajet illisible" in result["planets"][0]["note"]
    assert "Impossible de vérifier la destination" in result["planets"][0]["note"]  # le message du jeu est repris
    logs = [e["msg"] for e in game_client.get("/api/status?limit=60").json()["logs"]]
    assert any("non envoyée" in line and EGIDE in line for line in logs), logs


def test_a_planet_that_ran_out_of_recyclers_is_skipped_and_the_next_one_still_goes(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 3}, CONCORDE: {I: 2}}, in_s=45, delay=25, travel={EGIDE: 20, CONCORDE: 10})
    game.set_foundry(recyclers={EGIDE: {}, CONCORDE: {I: 4}, STRATE: {}})  # Égide a tout envoyé ailleurs entre-temps
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 2 envoyée(s)"
    assert _sent(game) == [(CONCORDE, "B18 55 83", I, 2)]
    assert {p["name"]: p["status"] for p in bot.foundry_store.state()["result"]["planets"]} == {EGIDE: "skipped", CONCORDE: "sent"}


def test_the_pass_follows_an_impact_that_moved_and_ignores_a_pass_that_comes_too_early(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 1}}, in_s=300, delay=10, travel={EGIDE: 10})
    assert game_client.portal.call(bot.foundry.run_pass).startswith("arrivée voulue à")  # trop tôt : rien n'est lu ni cliqué
    assert _sent(game) == []
    game.set_foundry(ops=[{**FOUNDRY, "in_s": 40}], debris_delay_s=-1000)  # l'impact a été avancé
    moved = time.time()
    armed = bot.foundry_store.state()["armed"]
    bot.foundry_store.set_state(armed={**armed, "retry_at": moved})  # le passage démarre maintenant
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    done = bot.foundry_store.state()["result"]
    assert abs(done["arrive_at"] - (moved + 50)) < 3  # arrivée recalée sur l'impact relu (40 s + 10 s)
    assert next(a["at"] for a in game.actions() if a["kind"] == "recycle") >= moved + 30  # départ = arrivée − 10 s de trajet


def test_an_expired_program_sends_nothing_and_is_cleared(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 1}}, in_s=300)
    armed = bot.foundry_store.state()["armed"]
    bot.foundry_store.set_state(armed={**armed, "arrive_at": time.time() - foundry_pass.LATE_LIMIT_SECONDS - 5})
    assert game_client.portal.call(bot.foundry.run_pass).startswith("trop tard")
    assert _sent(game) == [] and bot.foundry_store.state()["armed"] is None


def test_the_pass_is_interrupted_by_manual_control_and_comes_back_without_sending_twice(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 2}}, in_s=300, travel={EGIDE: 10})
    now = time.time()
    armed = bot.foundry_store.state()["armed"]
    bot.foundry_store.set_state(armed={**armed, "retry_at": now, "arrive_at": now + 15, "planets": [{**armed["planets"][0], "depart_at": now + 5}]})
    bot._manual = True  # contrôle manuel : le garde-fou arrête le passage
    result = game_client.portal.call(bot.foundry.run_pass)
    assert "interrompu" in result and "nouvel essai" in result and _sent(game) == []
    assert bot.foundry_store.state()["armed"]["retry_at"] > time.time()
    bot._manual = False
    game.set_foundry(ops=[{**FOUNDRY, "in_s": 1}], debris_delay_s=-1000, travel={EGIDE: 10})
    bot.foundry_store.set_state(armed={**bot.foundry_store.state()["armed"], "retry_at": None, "arrive_at": time.time() + 12})
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    assert _sent(game) == [(EGIDE, "B18 55 83", I, 2)]


# ------------------------------------------------------------------ API et fonctionnalité
def test_the_api_saves_the_delay_and_the_target_refuses_bad_ones_and_follows_the_steps(game_client, game):
    assert game_client.get("/api/foundry").json()["settings"] == {"delay_s": 30, "target": ""}
    assert game_client.put("/api/foundry", json={"delay_s": 45, "target": "b185583"}).json()["settings"] == {"delay_s": 45, "target": "B18 55 83"}
    assert game_client.put("/api/foundry", json={"delay_s": 4000, "target": "B18 55 83"}).status_code == 422
    assert game_client.put("/api/foundry", json={"delay_s": 45, "target": "Fonderie"}).status_code == 422
    _prepare(game_client, game, in_s=300, delay=45)
    body = game_client.post("/api/foundry/recognize").json()
    assert body["operation"]["address"] == "B18 55 83" and "impact à" in body["message"]
    body = game_client.post("/api/foundry/scan").json()
    assert [p["name"] for p in body["scan"]["planets"]] == [CONCORDE, EGIDE]
    body = game_client.put("/api/foundry/selection", json={"selection": {EGIDE: {I: 2, II: 1}, "Inconnue": {I: 1}}}).json()
    assert body["selection"] == {EGIDE: {I: 2, II: 1}}
    body = game_client.post("/api/foundry/arm").json()
    assert body["armed"]["planets"][0]["name"] == EGIDE and "programmé" in body["message"] and body["armed"]["target"] == "B18 55 83"
    body = game_client.delete("/api/foundry/arm").json()
    assert body["armed"] is None and body["message"] == "Envoi annulé."


def test_foundry_is_an_urgent_self_timed_feature_with_its_own_settings_tab(game_client):
    features = {f["id"]: f for f in game_client.get("/api/features").json()["features"]}
    assert features["foundry"]["self_timed"] and features["foundry"]["label"] == "Fonderie (événement)"
    from app.features import FEATURES
    assert next(f for f in FEATURES if f.id == "foundry").urgent

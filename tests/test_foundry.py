"""Fonderie : lecture des textes du jeu, réglage, reconnaissance de l'attaque groupée, scan des recycleurs et envoi à l'heure dite
(impact + délai) dans le faux jeu (carte « Attaque groupée » d'Opérations et page Recyclage, relevées sur Kael le 08/12/2026)."""

import time

import pytest

from app import foundry_pass
from app.foundry import (FoundryError, FoundryStore, build_operation, clamp_to_stock, clean_counts, engagement_epoch, is_foundry,
                         parse_address, parse_countdown, pick_foundry, validate)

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
    assert validate({"delay_s": 45}) == {"delay_s": 45} and validate({}) == {"delay_s": 30}
    for bad in (-1, 3601, 1.5, "30", True):
        with pytest.raises(FoundryError):
            validate({"delay_s": bad})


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
    store.arm({"engagement_at": 1000.0, "target": "Fonderie de X", "address": "B18 55 83"}, [{"name": "A", "counts": {I: 2}, "status": ""}], 12, 5.0)
    again = FoundryStore(str(tmp_path))
    assert again.get() == {"delay_s": 12} and again.state()["selection"] == {"A": {I: 2}} and again.state()["armed"]["send_at"] == 1012.0


# ------------------------------------------------------------------ dans le faux jeu
def _bot(client):
    return client.app.state.bot


def _prepare(client, game, in_s=20, delay=2, recyclers=None, planets=True, **more):
    """Attaque groupée sur une Fonderie dans `in_s` secondes ; planètes scannées ; fonctionnalité activée."""
    if planets:
        assert len(client.post("/api/planets/scan").json()["planets"]) == 3
    assert client.put("/api/features/foundry", json={"enabled": True}).status_code == 200
    assert client.put("/api/foundry", json={"delay_s": delay}).status_code == 200
    game.set_foundry(ops=[{**FOUNDRY, "in_s": in_s}], recyclers=recyclers or {EGIDE: {I: 6, II: 3}, CONCORDE: {I: 4}, STRATE: {}}, **more)


def _recognize_and_scan(client):
    bot = _bot(client)
    assert "impact à" in client.portal.call(bot.foundry.recognize)
    assert "planète(s) avec des recycleurs" in client.portal.call(bot.foundry.scan)


def _sent(game):
    return [(a["planet"], a["address"], a["unit"], a["count"]) for a in game.actions() if a["kind"] == "recycle"]


def test_recognition_reads_the_foundry_card_with_its_address_and_impact_time(game_client, game):
    _prepare(game_client, game, in_s=300)
    now = time.time()
    message = game_client.portal.call(_bot(game_client).foundry.recognize)
    op = _bot(game_client).foundry_store.state()["operation"]
    assert op["target"] == "Fonderie de FROZEN" and op["address"] == "B18 55 83" and abs(op["engagement_at"] - (now + 300)) < 5
    assert "B18 55 83" in message and not op["resolving"]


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
    _recognize_and_scan(game_client)
    scan = bot.foundry_store.state()["scan"]
    assert {p["name"]: p["stocks"] for p in scan["planets"]} == {CONCORDE: {I: 4, II: 0}, EGIDE: {I: 6, II: 3}}  # Strate n'en a pas
    bot.foundry_store.set_selection({EGIDE: {I: 6}})
    game.set_foundry(ops=[{**FOUNDRY, "in_s": 300}], recyclers={EGIDE: {I: 2}, CONCORDE: {}, STRATE: {}})  # le stock a baissé entre-temps
    game_client.portal.call(bot.foundry.scan)
    assert bot.foundry_store.state()["selection"] == {EGIDE: {I: 2}}


def test_programming_needs_the_switch_a_recognised_attack_and_a_choice_of_recyclers(game_client, game):
    bot = _bot(game_client)
    assert "désactivée" in bot.foundry.arm()
    _prepare(game_client, game, in_s=300)
    assert "Reconnaissez d'abord" in bot.foundry.arm()
    _recognize_and_scan(game_client)
    assert "Choisissez d'abord" in bot.foundry.arm()
    bot.foundry_store.set_selection({EGIDE: {I: 2}})
    assert "Envoi programmé à" in bot.foundry.arm()
    armed = bot.foundry_store.state()["armed"]
    assert armed["send_at"] == armed["operation"]["engagement_at"] + 2 and armed["planets"] == [{"name": EGIDE, "counts": {I: 2}, "status": ""}]
    assert bot.foundry.next_due() == armed["send_at"] - foundry_pass.PREP_LEAD_SECONDS
    assert "annulé" in bot.foundry.disarm() and bot.foundry.next_due() is None


def _ready(client, game, selection, in_s, delay=0, recyclers=None, **more):
    """Scan fait, puis impact dans `in_s` secondes (fixé APRÈS le scan, qui prend plusieurs secondes), reconnu, choisi et programmé."""
    stock = recyclers or {EGIDE: {I: 6, II: 3}, CONCORDE: {I: 4}, STRATE: {}}
    _prepare(client, game, in_s=300, delay=delay, recyclers=stock)
    bot = _bot(client)
    assert "planète(s) avec des recycleurs" in client.portal.call(bot.foundry.scan)
    game.set_foundry(ops=[{**FOUNDRY, "in_s": in_s}], **more)
    assert "impact à" in client.portal.call(bot.foundry.recognize)
    bot.foundry_store.set_selection(selection)
    assert "Envoi programmé" in bot.foundry.arm()
    return bot


def test_the_pass_waits_for_impact_plus_delay_then_sends_the_chosen_recyclers_in_the_order_of_the_scan(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 5, II: 1}, CONCORDE: {I: 9}}, in_s=14, delay=2)  # 9 demandés, 4 en stock ; la préparation prend ~7 s
    send_at = bot.foundry_store.state()["armed"]["send_at"]
    assert game_client.portal.call(bot.foundry.run_pass) == "2 planète(s) sur 2 envoyée(s)"
    sent = [a for a in game.actions() if a["kind"] == "recycle"]
    assert sorted((a["planet"], a["unit"], a["count"], a["address"]) for a in sent) == sorted([
        (CONCORDE, I, 4, "B18 55 83"), (EGIDE, I, 5, "B18 55 83"), (EGIDE, II, 1, "B18 55 83")])  # jamais plus que le stock
    assert send_at <= min(a["at"] for a in sent) < send_at + 3  # le premier départ est à l'heure dite, pas avant
    state = bot.foundry_store.state()
    assert state["armed"] is None and state["result"]["summary"] == "2 planète(s) sur 2 envoyée(s)"
    assert [p["status"] for p in state["result"]["planets"]] == ["sent", "sent"]


def test_the_launch_waits_for_the_debris_that_appear_after_the_impact(game_client, game, monkeypatch):
    monkeypatch.setattr(foundry_pass, "RETYPE_SECONDS", 0.5)
    bot = _ready(game_client, game, {EGIDE: {I: 3}}, in_s=12, debris_delay_s=3)  # « Lancer » ne se débloque que 3 s après l'impact
    send_at = bot.foundry_store.state()["armed"]["send_at"]
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    assert _sent(game) == [(EGIDE, "B18 55 83", I, 3)]
    assert next(a["at"] for a in game.actions() if a["kind"] == "recycle") >= send_at + 3 - 0.2  # pas avant les débris


def test_a_launch_that_stays_blocked_is_not_sent_and_the_reason_is_in_the_journal(game_client, game, monkeypatch):
    monkeypatch.setattr(foundry_pass, "READY_GRACE_SECONDS", 2.0)
    monkeypatch.setattr(foundry_pass, "RETYPE_SECONDS", 0.5)
    bot = _ready(game_client, game, {EGIDE: {I: 3}}, in_s=10, debris_delay_s=600)  # jamais de débris pendant le test
    assert game_client.portal.call(bot.foundry.run_pass) == "0 planète(s) sur 1 envoyée(s)"
    assert _sent(game) == []
    result = bot.foundry_store.state()["result"]
    assert result["planets"][0]["status"] == "failed" and "reste bloqué" in result["planets"][0]["note"]
    logs = [e["msg"] for e in game_client.get("/api/status?limit=60").json()["logs"]]
    assert any("non envoyée" in line and EGIDE in line for line in logs), logs


def test_a_planet_that_ran_out_of_recyclers_is_skipped_and_the_next_one_still_goes(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 3}, CONCORDE: {I: 2}}, in_s=14)
    game.set_foundry(recyclers={EGIDE: {}, CONCORDE: {I: 4}, STRATE: {}})  # Égide a tout envoyé ailleurs entre-temps
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 2 envoyée(s)"
    assert _sent(game) == [(CONCORDE, "B18 55 83", I, 2)]
    assert [p["status"] for p in bot.foundry_store.state()["result"]["planets"]] == ["sent", "skipped"]  # ordre du scan : Concorde, puis Égide


def test_the_pass_follows_an_impact_that_moved_and_ignores_a_pass_that_comes_too_early(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 1}}, in_s=300, delay=1)
    assert game_client.portal.call(bot.foundry.run_pass).startswith("envoi programmé à")  # 3 min avant : trop tôt, rien n'est lu ni cliqué
    assert _sent(game) == []
    game.set_foundry(ops=[{**FOUNDRY, "in_s": 15}])  # l'impact a été avancé
    moved = time.time()
    bot.foundry_store.set_state(armed={**bot.foundry_store.state()["armed"], "send_at": moved + 3})  # le passage démarre maintenant
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    assert abs(bot.foundry_store.state()["result"]["send_at"] - (moved + 16)) < 2  # heure d'envoi recalée sur l'impact relu (15 s + 1 s)
    assert next(a["at"] for a in game.actions() if a["kind"] == "recycle") >= moved + 15


def test_an_expired_program_sends_nothing_and_is_cleared(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 1}}, in_s=300)
    armed = bot.foundry_store.state()["armed"]
    bot.foundry_store.set_state(armed={**armed, "send_at": time.time() - foundry_pass.LATE_LIMIT_SECONDS - 5})
    assert game_client.portal.call(bot.foundry.run_pass).startswith("trop tard")
    assert _sent(game) == [] and bot.foundry_store.state()["armed"] is None


def test_the_pass_is_interrupted_by_manual_control_and_comes_back_without_sending_twice(game_client, game):
    bot = _ready(game_client, game, {EGIDE: {I: 2}}, in_s=20)
    bot.foundry_store.set_state(armed={**bot.foundry_store.state()["armed"], "send_at": time.time() + 3})
    bot._manual = True  # contrôle manuel : le garde-fou arrête le passage
    result = game_client.portal.call(bot.foundry.run_pass)
    assert "interrompu" in result and "nouvel essai" in result and _sent(game) == []
    assert bot.foundry_store.state()["armed"]["retry_at"] > time.time()
    bot._manual = False
    bot.foundry_store.set_state(armed={**bot.foundry_store.state()["armed"], "retry_at": None, "send_at": time.time() + 3})
    assert game_client.portal.call(bot.foundry.run_pass) == "1 planète(s) sur 1 envoyée(s)"
    assert _sent(game) == [(EGIDE, "B18 55 83", I, 2)]


# ------------------------------------------------------------------ API et fonctionnalité
def test_the_api_saves_the_delay_refuses_a_bad_one_and_follows_the_steps(game_client, game):
    assert game_client.get("/api/foundry").json()["settings"] == {"delay_s": 30}
    assert game_client.put("/api/foundry", json={"delay_s": 45}).json()["settings"] == {"delay_s": 45}
    assert game_client.put("/api/foundry", json={"delay_s": 4000}).status_code == 422
    _prepare(game_client, game, in_s=300)
    body = game_client.post("/api/foundry/recognize").json()
    assert body["operation"]["address"] == "B18 55 83" and "impact à" in body["message"]
    body = game_client.post("/api/foundry/scan").json()
    assert [p["name"] for p in body["scan"]["planets"]] == [CONCORDE, EGIDE]
    body = game_client.put("/api/foundry/selection", json={"selection": {EGIDE: {I: 2, II: 1}, "Inconnue": {I: 1}}}).json()
    assert body["selection"] == {EGIDE: {I: 2, II: 1}}
    body = game_client.post("/api/foundry/arm").json()
    assert body["armed"]["planets"][0]["name"] == EGIDE and "programmé" in body["message"]
    body = game_client.delete("/api/foundry/arm").json()
    assert body["armed"] is None and body["message"] == "Envoi annulé."


def test_foundry_is_an_urgent_self_timed_feature_with_its_own_settings_tab(game_client):
    features = {f["id"]: f for f in game_client.get("/api/features").json()["features"]}
    assert features["foundry"]["self_timed"] and features["foundry"]["label"] == "Fonderie (événement)"
    from app.features import FEATURES
    assert next(f for f in FEATURES if f.id == "foundry").urgent

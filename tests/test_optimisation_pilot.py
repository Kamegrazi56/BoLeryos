"""Pilotage économique. Les clics de ces tests vont uniquement vers le faux jeu."""

from unittest.mock import AsyncMock

import pytest

from app.features import IncompletePass
from app.optimisation_control import CATALOG, OptimisationControl
from app.optimisation_pass import Deferred, Payment
from app.planets import Interrupted
from app.recruiter import PopCard
from tests.test_optimisation import colony, record

URL = "/api/optimisation"
DOMAINS = list(CATALOG)
BUILD, LAB, ARMY = DOMAINS
NORTH, EAST, SOUTH = "8-50-Concorde", "6-79-Egide", "9-169-Strate"


def settings(client, domains=DOMAINS, enabled=True):
    revision = client.get(URL).json()["control"]["revision"]
    response = client.put(URL + "/settings", json={"revision": revision, "enabled": enabled, "domains": domains})
    assert response.status_code == 200, response.text
    return response.json()


def order(client, domain, name, key, target):
    revision = client.get(URL).json()["control"]["revision"]
    body = {"planet": name, "domain": domain, "item": key, "target": target}
    return client.post(URL + "/orders", json={"order": body, "revision": revision})


def test_default_origin_validation_and_revision(client):
    control = client.get(URL).json()["control"]
    assert not control["enabled"] and not control["domains"] and not control["orders"]
    request = {"enabled": True, "domains": [BUILD], "revision": 0}
    api = URL + "/settings"
    assert client.put(api, headers={"origin": "http://ailleurs.invalid"}, json=request).status_code == 403
    for patch in ({"enabled": 1}, {"domains": []}, {"domains": ["explorations"]},
                  {"domains": [BUILD, BUILD]}, {"orders": []}):
        assert client.put(api, json=request | patch).status_code == 422
    assert client.put(api, json=request).status_code == 200
    assert client.put(api, json=request).status_code == 409
    assert not any(client.get(URL).json()["control"]["features"].values())
    assert [f["id"] for f in client.get("/api/features").json()["features"] if f["optimised"]] == [BUILD]
    assert settings(client, [BUILD], False)["enabled"] is False


def test_persistence_keeps_instances_separate_and_fails_closed(tmp_path):
    first = OptimisationControl(str(tmp_path))
    first.save(enabled=True, domains=[BUILD], orders=[
        {"planet": NORTH, "domain": BUILD, "item": "hangar-de-fer", "target": 10}])
    assert OptimisationControl(str(tmp_path)).policy == first.policy
    assert not OptimisationControl(None).manages(BUILD)
    first.path.write_text("illisible")
    assert OptimisationControl(str(tmp_path)).error


def test_one_priority_per_planet_and_no_side_effect_on_read(client):
    bot = client.app.state.bot
    a, b = colony("A"), colony("B")
    record(bot, a, b)
    settings(client, [BUILD, LAB])
    assert order(client, BUILD, "A", "hangar-de-fer", 13).status_code == 200
    assert order(client, LAB, "A", "technologie-energie", 16).status_code == 422
    assert order(client, LAB, "B", "technologie-laser", 13).status_code == 422
    assert order(client, LAB, "B", "technologie-energie", 16).status_code == 200
    data = client.get(URL).json()
    assert data["planets"][0]["building"]["id"] == "hangar-de-fer"
    assert data["planets"][0]["army"]["status"] == "Réservé"
    assert data["research"]["planet"] == "B" and data["research"]["target"] == 16
    assert data["planets"][1]["building"]["id"] is None
    assert order(client, ARMY, "A", "mineur", 1600).status_code == 409
    assert order(client, BUILD, "inconnue", "mine-de-fer", 30).status_code == 409
    assert order(client, BUILD, "A", "mine-de-fer", 31).status_code == 422
    a.buildings["hangar-de-fer"] = 13
    record(bot, a, b)
    assert len(client.get(URL).json()["control"]["orders"]) == 2
    assert [o.planet for o in bot.optimisation.complete(bot.inventory.get())] == ["A"]
    assert client.get(URL).json()["planets"][0]["building"]["id"] == "mine-de-fer"
    response = client.post(URL + "/orders/cancel", json={"revision": bot.optimisation.policy.revision, "planet": "B"})
    assert response.json()["orders"] == []


def test_passes_transmit_the_three_priorities_once_and_keep_lists(game_client, game):
    c, bot = game_client, game_client.app.state.bot
    c.post("/api/planets/scan").raise_for_status()
    c.post("/api/constructions/inventory/refresh").raise_for_status()
    bot.constructions.replace({"queue": [{"building": "mine-de-fer", "level": 45}]})
    bot.researches.replace({"planet": NORTH, "queue": [{"research": "technologie-laser", "level": 29}]})
    bot.populations.replace({"queue": [{"population": "mineur", "mode": "fixed", "amount": 36}]})
    stores = [bot.constructions, bot.researches, bot.populations]
    before = [s.get() for s in stores]
    settings(c)
    for domain, planet, key, target in [(BUILD, NORTH, "centrale-energetique", 28),
                                        (LAB, EAST, "technologie-energie", 21),
                                        (ARMY, SOUTH, "ingenieur", 7)]:
        resp = order(c, domain, planet, key, target)
        assert resp.status_code == 200, resp.text
    assert game.actions() == []
    # L'activation des trois fonctions séparées n'est plus nécessaire.
    bot.scheduler._on = True
    assert all(not bot.scheduler.store.get(fid)["enabled"] for fid in DOMAINS)
    for runner, kind, expected in [(bot.builder, "building", [NORTH]), (bot.recruiter, "production", [NORTH, SOUTH]),
                                    (bot.researcher, "research", [EAST])]:
        result = c.portal.call(runner.run_pass)
        actions = [a for a in game.actions() if a["kind"] == kind]
        assert [a["planet"] for a in actions] == expected, (result, c.get(URL).json()["warnings"], actions)
    assert [a["name"] for a in game.actions()] == ["Centrale Énergétique", "Ingénieur", "Ingénieur", "Technologie Énergie"]
    assert game.actions()[2]["qty"] == 7
    assert [s.get() for s in stores] == before
    assert c.get(URL).json()["research"]["status"] == "En recherche"


def test_never_runs_on_stopped_bot_disconnected_session_or_stale_inventory(client, monkeypatch):
    bot = client.app.state.bot
    record(bot, colony())
    settings(client)
    assert "interrompue" in client.portal.call(bot.builder.run_pass)
    bot.scheduler._on = True
    with pytest.raises(IncompletePass, match="interrompue"):
        client.portal.call(bot.builder.run_pass)
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)

    async def scan(source):
        return bot.supervisor.scan_summary()

    async def failed(source):
        return None

    monkeypatch.setattr(bot.supervisor, "scan_locked", scan)
    monkeypatch.setattr(bot.inventory_reader, "update", failed)
    with pytest.raises(IncompletePass, match="inventaire indisponible"):
        client.portal.call(bot.builder.run_pass)


def test_recheck_excludes_disputed_planet_and_rejects_mismatched_map(client, monkeypatch):
    bot = client.app.state.bot
    a, b = colony("A"), colony("B")
    record(bot, a, b)
    settings(client, [BUILD])
    bot.scheduler._on = True
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    seen = []

    async def scan(source):
        return bot.supervisor.scan_summary()

    async def refresh(source):
        bot.inventory.set([{"name": p.name, "levels": p.buildings, "stocks": p.stock, "units": p.units}
                           for p in (a, b)], source, bot.inventory.get()["researches"])
        return bot.inventory.get()["planets"]

    async def launch(bot, payment):
        seen.append(payment.row["name"])

    monkeypatch.setattr(bot.supervisor, "scan_locked", scan)
    monkeypatch.setattr(bot.inventory_reader, "update", refresh)
    monkeypatch.setattr("app.optimisation_pass._launch", launch)
    monkeypatch.setattr(bot.builder, "_remember", AsyncMock())
    bot.supervisor.scanned_planets[0]["fer"] = 1
    client.portal.call(bot.builder.run_pass)
    assert seen == ["B"]
    bot.supervisor.scanned_planets[1]["name"] = "A"
    with pytest.raises(IncompletePass, match="ambiguës"):
        client.portal.call(bot.builder.run_pass)
    assert seen == ["B"]


def test_scheduler_uses_the_same_recommendation_without_opening_the_ui(game_client, game):
    c, bot = game_client, game_client.app.state.bot
    c.post("/api/planets/scan").raise_for_status()
    c.post("/api/constructions/inventory/refresh").raise_for_status()
    bot.constructions.replace({"queue": [{"building": "mine-de-fer", "level": 44}]})
    settings(c, [BUILD])
    bot.scheduler._on = True
    forecast = c.get(URL).json()
    planned = {r["name"]: r["building"] for r in forecast["planets"] if r["building"]["status"] == "Finançable"}
    assert planned and all(a["id"] == "centrale-energetique" for a in planned.values())
    assert c.portal.call(bot.scheduler.step)
    sent = [a for a in game.actions() if a["kind"] == "building"]
    assert sent and len({a["planet"] for a in sent}) == len(sent)
    for action in sent:
        advice = planned[action["planet"]]
        assert action["name"] == advice["label"] and action["level_after"] == advice["target"]
    assert bot.constructions.get()["queue"][0]["building"] == "mine-de-fer"
    assert not bot.scheduler._task


def test_mixed_mode_reservation_then_return_to_list(game_client, game):
    c, bot = game_client, game_client.app.state.bot
    c.post("/api/planets/scan").raise_for_status()
    c.post("/api/constructions/inventory/refresh").raise_for_status()
    bot.populations.replace({"queue": [{"population": "ingenieur", "mode": "fixed", "amount": 3,
                                        "planets": [EAST, NORTH]}]})
    settings(c, [BUILD])
    order(c, BUILD, EAST, "hangar-de-fer", 17).raise_for_status()
    c.portal.call(bot.recruiter.run_pass)
    assert [a["planet"] for a in game.actions()] == [NORTH]
    settings(c, [BUILD], False)
    c.portal.call(bot.recruiter.run_pass)
    assert [a["planet"] for a in game.actions()] == [NORTH, EAST]


def test_manual_construction_runs_only_the_saved_list_and_leaves_research_automatic(game_client, game):
    c, bot = game_client, game_client.app.state.bot
    c.post("/api/planets/scan").raise_for_status()
    c.post("/api/constructions/inventory/refresh").raise_for_status()
    bot.constructions.replace({"planets": [NORTH], "queue": [{"building": "centrale-energetique", "level": 30}]})
    c.put(URL + "/settings", json={"revision": 0, "enabled": True}).raise_for_status()
    order(c, BUILD, NORTH, "mine-de-fer", 41).raise_for_status()
    order(c, LAB, EAST, "technologie-energie", 21).raise_for_status()
    c.put("/api/features/" + BUILD, json={"enabled": True}).raise_for_status()
    assert not bot.optimisation.active(BUILD) and bot.optimisation.active(LAB) and bot.optimisation.active(ARMY)
    bot.scheduler._on = True
    assert c.portal.call(bot.scheduler.step)
    assert [(a["planet"], a["name"]) for a in game.actions()] == [(NORTH, "Centrale Énergétique")]
    assert bot.optimisation.policy.orders[0].planet == NORTH and NORTH not in bot.optimisation.priorities()
    assert c.portal.call(bot.scheduler.step)
    assert [a["planet"] for a in game.actions() if a["kind"] == "production"] == [NORTH, SOUTH]
    assert c.portal.call(bot.scheduler.step)
    assert [(a["planet"], a["name"]) for a in game.actions()] == [
        (NORTH, "Centrale Énergétique"), (NORTH, "Ingénieur"), (SOUTH, "Ingénieur"), (EAST, "Technologie Énergie")]


def test_last_check_rejects_insufficient_funds_or_control_change(client, monkeypatch):
    bot = client.app.state.bot
    record(bot, colony())
    settings(client, [BUILD, ARMY])
    bot.scheduler._on = True
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    plan = client.get(URL).json()
    row = plan["planets"][0]
    row["building"]["cost"] = {"fer": 900}
    choice = {"id": "ingenieur", "target": 1, "cost": {"fer": 300, "cristal": 100, "ether": 100}}
    payment = Payment(ARMY, 1, row, choice, plan["research"], plan["inventory_at"])

    async def left(planet):
        return False

    async def staff():
        return {"ingénieur": PopCard("Ingénieur", 42, 0, {"Fer": 300, "Cristal": 100, "Éther": 100}, 1, True)}

    async def stock():
        return {"Fer": 1000, "Cristal": 100, "Éther": 100}

    monkeypatch.setattr(bot.recruiter, "_left_planet", left)
    monkeypatch.setattr(bot.recruiter, "_read_pop_cards", staff)
    monkeypatch.setattr(bot.recruiter, "_stocks", stock)
    with pytest.raises(Deferred, match="ressources"):
        client.portal.call(payment.verify, bot.recruiter)
    with pytest.raises(Deferred, match="quantité"):
        client.portal.call(payment.verify, bot.recruiter, 2)
    settings(client, [], False)
    with pytest.raises(Interrupted):
        client.portal.call(payment.verify, bot.recruiter)

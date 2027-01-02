"""Pilotage des dépenses par planète, sans toucher au jeu réel."""

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.optimisation_control import OptimisationControl
from app.optimisation_pass import Payment, _remember_queue, _reserved
from app.planets import Interrupted
from tests.conftest import GameHandle
from tests.test_optimisation import colony, record
from tests.test_optimisation_autonomy import _pilot_game, switch_domain
from tests.test_optimisation_pilot import ARMY, BUILD, EAST, LAB, NORTH, SOUTH, URL, order, settings


def switch(client: TestClient, domain: str, planet: str, enabled: bool) -> dict:
    revision = client.app.state.bot.optimisation.policy.revision
    response = client.put(f"{URL}/planets/{domain}", json={
        "revision": revision, "planet": planet, "enabled": enabled,
    })
    response.raise_for_status()
    return response.json()


def test_planet_switches_are_independent_and_survive_restart(client: TestClient, tmp_path: Path) -> None:
    bot = client.app.state.bot
    bot.optimisation = OptimisationControl(str(tmp_path))
    record(bot, colony(NORTH), colony(EAST), colony(SOUTH))
    bot.scheduler.update(BUILD, {"enabled": True, "min_minutes": 5, "max_minutes": 10})
    state = switch(client, BUILD, NORTH, True)
    assert state["domains"] == [BUILD] and not state["features"][BUILD]
    assert switch(client, BUILD, NORTH, True)["revision"] == state["revision"]
    assert bot.scheduler.store.get(BUILD)["min_minutes"] == 5
    switch(client, ARMY, SOUTH, True)
    switch(client, BUILD, EAST, True)
    switch(client, BUILD, NORTH, False)
    switch_domain(client, ARMY, False)
    switch_domain(client, ARMY, True)
    settings(client, [], False)
    settings(client)
    control = OptimisationControl(str(tmp_path))
    assert control.policy.planet_selection == {BUILD: [EAST], ARMY: [SOUTH]}
    for name in (NORTH, EAST, SOUTH, "Nouvelle"):
        assert control.active(BUILD, name) == (name == EAST)
        assert control.active(ARMY, name) == (name == SOUTH)
        assert control.active(LAB, name)
    state = switch(client, BUILD, EAST, False)
    assert state["domains"] == [LAB, ARMY] and not state["features"][BUILD]
    assert not bot.scheduler._enabled(BUILD) and bot.scheduler._enabled(ARMY)
    assert not OptimisationControl(None).policy.planet_selection


def test_unknown_ambiguous_stale_or_suspended_switch_cannot_enable_spending(client: TestClient) -> None:
    bot = client.app.state.bot
    path = f"{URL}/planets/{BUILD}"
    record(bot, colony(NORTH), colony(EAST))
    body = {"enabled": True, "revision": 0, "planet": NORTH}
    assert client.put(path, headers={"origin": "http://ailleurs.invalid"}, json=body).status_code == 403
    assert client.put(f"{URL}/planets/{LAB}", json=body).status_code == 422
    for patch in ({"enabled": 1}, {"planet": ""}, {"planet": None}, {"domains": [LAB]}):
        assert client.put(path, json=body | patch).status_code == 422
    assert client.put(path, json=body | {"planet": SOUTH}).status_code == 409
    record(bot, colony(NORTH), colony(NORTH.lower()))
    assert client.put(path, json=body).status_code == 409
    record(bot, colony(NORTH), colony(EAST))
    state = switch(client, ARMY, EAST, True)
    assert state["revision"] == 1 and client.put(path, json=body).status_code == 409
    bot.optimisation.suspend(ARMY)
    body["revision"] = bot.optimisation.policy.revision
    assert client.put(f"{URL}/planets/{ARMY}", json=body).status_code == 409
    assert switch(client, BUILD, NORTH, True)["suspended"] == [ARMY]
    assert not bot.optimisation.active(ARMY)


def test_paused_order_no_longer_reserves_stock_or_blocks_training(client: TestClient) -> None:
    bot = client.app.state.bot
    north = colony(NORTH)
    north.stock.update(fer=800_000, cristal=500_000, ether=0)
    record(bot, north, colony(EAST))
    settings(client)
    order(client, BUILD, NORTH, "mine-de-fer", 30).raise_for_status()
    assert client.get(URL).json()["planets"][0]["army"]["status"] == "Réservé"
    state = switch(client, BUILD, NORTH, False)
    assert len(state["orders"]) == 1 and not bot.optimisation.priorities()
    assert order(client, BUILD, NORTH, "mine-de-fer", 30).status_code == 409
    first, second = client.get(URL).json()["planets"]
    assert first["building"]["cost"] and first["army"]["status"] == "Finançable"
    assert not any(_reserved(bot, ARMY, first).values()) and any(_reserved(bot, ARMY, second).values())
    switch(client, ARMY, NORTH, False)
    assert not any(_reserved(bot, LAB, first).values())
    switch(client, BUILD, NORTH, True)
    assert set(bot.optimisation.priorities()) == {NORTH}


def test_last_check_refuses_an_unselected_planet_even_with_current_revision(client: TestClient) -> None:
    bot = client.app.state.bot
    record(bot, colony(NORTH), colony(EAST))
    state = switch(client, ARMY, EAST, True)
    bot.scheduler._on = True
    payment = Payment(ARMY, state["revision"], {"name": NORTH}, {}, {}, time.time())
    with pytest.raises(Interrupted, match="pilotage arrêté"):
        client.portal.call(payment.verify, bot.recruiter)


def test_excluded_queues_do_not_advance_the_next_pass(client: TestClient) -> None:
    bot = client.app.state.bot
    record(bot, colony(NORTH), colony(EAST), colony(SOUTH))
    switch(client, BUILD, NORTH, True)
    switch(client, ARMY, EAST, True)
    end = time.time() + 7200
    bot.builder._note(NORTH, end=end)
    bot.builder._note(EAST, wait=end - 6000)
    bot.recruiter.batches[NORTH] = ("mineur", 100, end - 5000)
    bot.recruiter.batches[EAST] = ("mineur", 200, end - 1000)
    plan = client.get(URL).json()
    _remember_queue(bot, BUILD, plan)
    _remember_queue(bot, ARMY, plan)
    assert bot.optimisation.next_queue == {BUILD: end, ARMY: end - 1000}
    assert bot.builder.next_due() == end and not bot.builder.needs_loop()
    switch(client, BUILD, SOUTH, True)
    assert bot.builder.needs_loop()


def test_fake_game_only_receives_the_two_selected_actions(game_client: TestClient, game: GameHandle) -> None:
    bot = game_client.app.state.bot
    scan = game_client.post("/api/planets/scan").json()
    assert not scan["error"]
    game_client.post("/api/constructions/inventory/refresh").raise_for_status()
    switch(game_client, BUILD, NORTH, True)
    switch(game_client, ARMY, SOUTH, True)
    assert not game.actions()
    bot.scheduler._on = True
    assert game_client.portal.call(bot.scheduler.step)
    assert game_client.portal.call(bot.scheduler.step)
    assert not game_client.portal.call(bot.scheduler.step)
    assert [(a["planet"], a["kind"]) for a in game.actions()] == [(NORTH, "building"), (SOUTH, "production")]


def test_no_supply_from_or_to_an_excluded_planet(game_client: TestClient, game: GameHandle) -> None:
    bot = _pilot_game(game_client, game)
    switch(game_client, BUILD, EAST, False)
    game_client.portal.call(bot.builder.run_pass)
    assert not any(a["kind"] == "transport" for a in game.actions())
    assert "Aucun surplus" in bot.optimisation.deliveries[NORTH]["message"]
    switch(game_client, BUILD, EAST, True)
    switch(game_client, BUILD, NORTH, False)
    game_client.portal.call(bot.builder.run_pass)
    assert not any(a["kind"] == "transport" or a["planet"] == NORTH for a in game.actions())
    assert NORTH not in bot.optimisation.deliveries

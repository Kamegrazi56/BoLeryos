"""Résultat du passage d'Optimisation, du relevé jusqu'au journal du bot."""

import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from playwright.async_api import Error as PlaywrightError

from app.planets import GameUiError, Interrupted, PlanetInfo
from tests.conftest import GameHandle
from tests.test_optimisation import colony, record
from tests.test_optimisation_pilot import BUILD, DOMAINS, EAST, LAB, NORTH, SOUTH, URL, order, settings


def _result(client: TestClient, domain: str) -> dict:
    features = client.get("/api/features").json()["features"]
    return next(f for f in features if f["id"] == domain)


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize(("failure", "reason"), [
    ("scan", "relevé des planètes indisponible"),
    ("inventory", "inventaire indisponible"),
    ("screen", "carte illisible"),
], ids=["planetes", "inventaire", "interface"])
def test_required_read_failure_stops_the_pass(client: TestClient, monkeypatch: pytest.MonkeyPatch, domain: str,
                                             failure: str, reason: str) -> None:
    bot = client.app.state.manager.resolve()
    p = colony()
    record(bot, p)  # Les données précédentes restent visibles même si la lecture échoue.
    settings(client, [domain])
    bot.scheduler._on = True
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    scan = AsyncMock(return_value=[PlanetInfo(p.name, "", tuple(p.stock.values()), "api")])
    inventory = AsyncMock(return_value=(bot.inventory.get()["planets"], bot.inventory.get()["researches"]))
    launch = AsyncMock(side_effect=GameUiError("carte illisible"))
    if failure == "scan":
        scan.side_effect = GameUiError("jeu en maintenance")
    elif failure == "inventory":
        inventory.side_effect = GameUiError("onglet absent")
    monkeypatch.setattr(bot.engine, "scan_planets", scan)
    monkeypatch.setattr(bot.engine, "read_inventory", inventory)
    monkeypatch.setattr("app.optimisation_pass._launch", launch)
    alert = AsyncMock(return_value=None)
    monkeypatch.setattr(bot, "on_alert", alert)

    assert client.portal.call(bot.scheduler.step)
    outcome = _result(client, domain)
    assert outcome["last_ok"] is False, outcome["last_result"]
    assert reason in outcome["last_result"] and "0 ordre" in outcome["last_result"]
    assert outcome["effective"] and outcome["last_optimised"] and outcome["next_in_s"] > 0
    assert not client.portal.call(bot.scheduler.step)
    scan.assert_awaited_once()
    assert inventory.await_count == (0 if failure == "scan" else 1)
    assert launch.await_count == (1 if failure == "screen" else 0)
    errors = [log for log in bot.logs() if log["feature"] == domain and log["level"] == "error"]
    assert len(errors) == 1 and outcome["last_result"] in errors[0]["msg"]
    alert.assert_awaited_once()
    assert alert.await_args.args[0].count(reason) == 1


def test_flights_count_only_in_the_pass_that_sent_them(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    bot = client.app.state.bot
    settings(client, [BUILD])
    bot.scheduler._on = True
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    plan = {"planets": [], "research": {}}
    read = AsyncMock(side_effect=[plan, GameUiError("nouveau relevé impossible")])
    monkeypatch.setattr("app.optimisation_pass._fresh_plan", read)

    async def interrupted(*args) -> None:
        bot.optimisation_fleet.departures = 2
        raise Interrupted("session perdue")

    monkeypatch.setattr("app.optimisation_pass._supply", interrupted)
    for count in (2, 0):
        bot.scheduler.wake(BUILD)
        assert client.portal.call(bot.scheduler.step)
        outcome = _result(client, BUILD)
        assert not outcome["last_ok"] and f"{count} ordre" in outcome["last_result"]


@pytest.mark.parametrize("cause", ["manual", "planning", "policy", "session"])
def test_only_unexpected_interruption_is_an_error(client: TestClient, monkeypatch: pytest.MonkeyPatch,
                                                 cause: str) -> None:
    bot = client.app.state.bot
    record(bot, colony())
    settings(client, [BUILD])
    bot.scheduler._on = True
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    monkeypatch.setattr(bot.supervisor, "scan_locked", AsyncMock(return_value=bot.supervisor.scan_summary()))

    async def interrupt(source: str) -> list[dict]:
        if cause == "planning":
            bot.planning.replace({"enabled": True, "days": {}})
        elif cause == "policy":
            bot.optimisation.save(fleet=False)
        else:
            bot._manual = cause == "manual"
            raise Interrupted("contrôle manuel" if bot._manual else "session perdue")
        return bot.inventory.get()["planets"]

    monkeypatch.setattr(bot.inventory_reader, "update", interrupt)
    launch = AsyncMock()
    monkeypatch.setattr("app.optimisation_pass._launch", launch)
    assert client.portal.call(bot.scheduler.step)
    outcome = _result(client, BUILD)
    assert outcome["last_ok"] is (cause != "session")
    assert "0 ordre" in outcome["last_result"]
    launch.assert_not_awaited()


def test_browser_fallback_and_insufficient_funds_are_normal(game_client: TestClient, game: GameHandle,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    bot = game_client.app.state.bot
    game.reset(stocks={str(i): {"Fer": 0, "Cristal": 0, "Éther": 0} for i in range(3)})
    game_client.portal.call(bot._page.reload)
    game_client.put("/api/preferences", json={"engine": "hybrid"}).raise_for_status()
    refused = AsyncMock(side_effect=GameUiError("lecture refusée (423)"))
    monkeypatch.setattr(bot.api_engine, "state", refused)
    game_client.put(URL + "/settings", json={
        "enabled": True, "domains": [BUILD], "revision": 0, "fleet": False,
    }).raise_for_status()
    bot.scheduler._on = True

    assert game_client.portal.call(bot.scheduler.step)
    outcome = _result(game_client, BUILD)
    # Un seul refus suffit pour basculer le scan ET l'inventaire sur le navigateur.
    refused.assert_awaited_once_with(fresh=True)
    assert outcome["last_ok"], outcome["last_result"]
    assert "aucun ordre" in outcome["last_result"] and not game.actions()
    assert all(row["building"]["status"] == "À financer" for row in game_client.get(URL).json()["planets"])


def _priority(game_client: TestClient, domain: str, planet: str) -> None:
    game_client.post("/api/planets/scan").raise_for_status()
    game_client.post("/api/constructions/inventory/refresh").raise_for_status()
    settings(game_client, [domain])
    item, level = ("centrale-energetique", 28) if domain == BUILD else ("technologie-energie", 21)
    order(game_client, domain, planet, item, level).raise_for_status()
    game_client.app.state.bot.scheduler._on = True


@pytest.mark.parametrize(("domain", "planet", "stage"), [
    (BUILD, NORTH, "relecture"), (BUILD, NORTH, "file"), (LAB, EAST, "file"),
])
def test_interrupted_after_first_debit_does_not_repeat_the_order(
    game_client: TestClient, game: GameHandle, monkeypatch: pytest.MonkeyPatch,
    domain: str, planet: str, stage: str,
) -> None:
    bot = game_client.app.state.manager.resolve()
    _priority(game_client, domain, planet)
    runner = bot.builder if domain == BUILD else bot.researcher
    check_debit = runner._debited
    failure = AsyncMock(side_effect=PlaywrightError("détail confidentiel"))

    async def debit(*args, **kwargs) -> bool:
        # Laisser le bot vérifier le vrai débit du faux jeu avant de couper la lecture.
        confirmed = await check_debit(*args, **kwargs)
        if confirmed:
            module = "app.builder" if domain == BUILD else "app.researcher"
            patch.setattr(module + ".read_queue_end", failure)
        return confirmed

    with monkeypatch.context() as patch:
        if stage == "file":
            patch.setattr(runner, "_debited", debit)
        else:
            patch.setattr(runner, "_remember", failure)
        assert game_client.portal.call(bot.scheduler.step)
    failure.assert_awaited_once()
    first = _result(game_client, domain)
    assert not first["last_ok"] and "1 ordre transmis" in first["last_result"], first["last_result"]
    assert "navigateur" in first["last_result"] and "confidentiel" not in first["last_result"]
    assert [a["planet"] for a in game.actions()] == [planet]
    launches = [e["msg"] for e in bot.logs() if e["feature"] == domain and e["kind"] == "launch"]
    assert len(launches) == 1 and planet in launches[0]
    assert (planet in bot.optimisation.priorities()) == (domain == LAB)
    assert bot.builder._occupied(planet) if domain == BUILD else bot.researcher.next_due() is not None
    if domain == BUILD and stage == "file":
        assert "fin estimée" in launches[0]
    assert not game_client.portal.call(bot.scheduler.step)

    bot.scheduler.wake(domain)
    assert game_client.portal.call(bot.scheduler.step)
    assert _result(game_client, domain)["last_ok"]
    assert [a["planet"] for a in game.actions()].count(planet) == 1


def test_unconfirmed_click_keeps_the_building_priority(game_client: TestClient, game: GameHandle,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    game.reset(no_debit=True)
    monkeypatch.setattr("app.builder.CONFIRM_SECONDS", 0.6)
    _priority(game_client, BUILD, NORTH)
    bot = game_client.app.state.bot
    for planet in (EAST, SOUTH):
        bot.builder._note(planet, end=time.time() + 3600)
    assert game_client.portal.call(bot.scheduler.step)
    assert bot.builder._unconfirmed == 1 and NORTH in bot.optimisation.priorities()
    assert not any(e["kind"] == "launch" and e["feature"] == BUILD for e in bot.logs())
    bot.scheduler.wake(BUILD)
    assert game_client.portal.call(bot.scheduler.step)
    assert [a["planet"] for a in game.actions()].count(NORTH) == 1

"""Relevés du jeu et demande d'un seul passage depuis le panneau Optimisation."""

import time
from unittest.mock import AsyncMock

import pytest

from app.optimisation_read import PlanetPrices
from app.optimisation_rules import ENERGY, IRON, SOLAR
from app.planets import Interrupted
from tests.test_optimisation import colony, record
from tests.test_optimisation_pilot import ARMY, BUILD, EAST, LAB, NORTH, SOUTH, URL, order, settings


def test_colony_8_uses_current_mine_cost_then_real_unit_price(client):
    bot = client.app.state.bot
    p = colony("Colonie 8", 28)
    p.stock = {"fer": 4_500_698, "cristal": 1_261_201, "ether": 1_839_652}
    record(bot, p, colony("Laboratoire", 30))
    bot.transporter.bookings[p.name] = (IRON, 29)
    settings(client, [BUILD])
    assert client.get(URL).json()["planets"][0]["building"]["status"] == "À financer"
    mine = {"level": 28, "costs": {"fer": 4_468_000, "cristal": 1_117_000}, "duration_s": 172800}
    bot.roi.set({p.name: {IRON: mine}})
    estimated = client.get(URL).json()["planets"][0]
    assert estimated["building"]["status"] == "Finançable"
    assert estimated["army"]["id"] == "ingenieur"
    assert estimated["army"]["target"] == 108 and not estimated["army"]["measured"]
    readings = bot.optimisation.readings
    readings.at = time.time()
    prices = PlanetPrices("", cards={"ingenieur": {"costs": {"fer": 258, "cristal": 86, "ether": 86}}})
    readings.planets[p.name] = prices
    army = client.get(URL).json()["planets"][0]["army"]
    assert army["measured"] and army["target"] == 126 and army["cost"]["fer"] == 32508
    readings.at -= 86401
    assert not client.get(URL).json()["planets"][0]["army"]["measured"]
    readings.at = time.time()
    prices.coords = "X00 00 00"
    assert not client.get(URL).json()["planets"][0]["army"]["measured"]
    bot.roi.set({p.name: {IRON: {**mine, "coords": prices.coords}}})
    data = client.get(URL).json()
    assert data["estimates"] and not data["planets"][0]["building"]["measured"]


def test_full_read_prices_all_three_domains_without_spending(game_client, game):
    client, bot = game_client, game_client.app.state.bot
    game.reset(empire_reversed=True)
    stores = [bot.constructions, bot.researches, bot.populations]
    saved = [s.get() for s in stores]
    before = bot.scheduler.summary()
    result = client.post(URL + "/refresh")
    assert result.status_code == 200, result.text
    assert result.json()["planets"] == 3
    assert not game.actions()
    assert bot.scheduler.summary() == before
    assert saved == [s.get() for s in stores]
    readings = bot.optimisation.readings
    assert time.time() - readings.at < 5
    assert not readings.error and not readings.progress
    for name in (NORTH, EAST, SOUTH):
        cards = readings.planets[name].cards
        assert cards[IRON]["costs"] == {"fer": 201765000, "cristal": 50441000}
        assert "usine-robot" in cards and "rempart-de-fer" in cards and "pilote" in cards
        assert cards[SOLAR]["level"] == 27
        assert cards[ENERGY]["level"] == 20
        assert cards["ingenieur"]["costs"] == {"fer": 258, "cristal": 86, "ether": 86}
    assert len(client.get("/api/constructions").json()["roi"]["rows"]) == 9
    settings(client)
    for domain, planet, key, target in [(BUILD, NORTH, SOLAR, 28), (LAB, EAST, ENERGY, 21),
                                        (ARMY, SOUTH, "ingenieur", 7)]:
        order(client, domain, planet, key, target).raise_for_status()
    data = client.get(URL).json()
    planets = {row["name"]: row for row in data["planets"]}
    assert data["research"]["measured"] and data["research"]["cost"]["ether"] == 2_000_000
    assert planets[NORTH]["building"]["measured"] and planets[NORTH]["building"]["cost"]["fer"] == 53730000
    assert planets[SOUTH]["army"]["measured"] and planets[SOUTH]["army"]["cost"]["fer"] == 7 * 258
    assert not game.actions()


def _later(bot, domains=(BUILD,)) -> None:
    bot.scheduler._on = True
    for domain in domains:
        bot.scheduler._runtime[domain].next_at = bot.scheduler._clock() + 1800


def test_forced_pass_refreshes_then_only_wakes_pilot_once(game_client, game):
    client, bot = game_client, game_client.app.state.bot
    game.set_prod(2, "Mineur", queue=14)
    bot.scheduler.update(LAB, {"enabled": True, "min_minutes": 5, "max_minutes": 6})
    bot.optimisation.save(enabled=True, domains=[BUILD, ARMY], suspended=[ARMY], fleet=False)
    _later(bot, (BUILD, LAB))
    separate = bot.scheduler._runtime[LAB].next_at
    body = {"revision": bot.optimisation.policy.revision}
    result = client.post(URL + "/run", json=body)
    assert result.status_code == 200, result.text
    assert result.json() == {"requested": [BUILD]}
    assert client.post(URL + "/run", json=body).status_code == 409
    assert not game.actions() and bot.scheduler.pending(BUILD)
    assert bot.scheduler._runtime[LAB].next_at == separate
    assert not bot.scheduler.pending(ARMY)
    data = client.get(URL).json()
    assert next(r["army"]["status"] for r in data["planets"] if r["name"] == SOUTH) == "En formation"
    assert client.portal.call(bot.scheduler.step)
    assert not client.portal.call(bot.scheduler.step)
    assert bot.scheduler._runtime[BUILD].last_ok and not bot.scheduler.pending(BUILD)
    assert game.actions() and all(a["kind"] == "building" for a in game.actions())
    assert len({a["planet"] for a in game.actions()}) == len(game.actions())


def test_force_keeps_other_timers_and_reuses_fresh_prices(client, monkeypatch):
    bot = client.app.state.bot
    settings(client, [LAB, ARMY])
    _later(bot, (LAB, ARMY))
    bot.optimisation.readings.at = time.time()
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    scan = AsyncMock()
    monkeypatch.setattr(bot.supervisor, "scan_locked", scan)
    answer = client.post(URL + "/run", json={"revision": bot.optimisation.policy.revision})
    assert answer.status_code == 200
    assert set(answer.json()["requested"]) == {LAB, ARMY}
    assert bot.scheduler.pending(LAB) and bot.scheduler.pending(ARMY)
    assert not bot.scheduler.pending(BUILD)
    scan.assert_not_awaited()


@pytest.mark.parametrize("reason", ["off", "disabled", "manual", "suspended", "busy", "revision", "planning", "lost"])
def test_run_rejects_unsafe_requests(client, monkeypatch, reason):
    bot = client.app.state.bot
    if reason != "disabled":
        bot.optimisation.save(enabled=True, domains=[BUILD], suspended=[BUILD] if reason == "suspended" else [])
    _later(bot)
    bot.scheduler._on = reason != "off"
    if reason != "lost":
        monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: "contrôle manuel" if reason == "manual" else None)
    if reason == "busy":
        monkeypatch.setattr(bot.work, "locked", lambda: True)
    if reason == "planning":
        bot.planning.replace({"enabled": True, "days": {}})
    before = bot.scheduler._runtime[BUILD].next_at
    revision = bot.optimisation.policy.revision
    response = client.post(URL + "/run", json={"revision": revision + int(reason == "revision")})
    assert response.status_code == 409, response.text
    assert bot.scheduler._runtime[BUILD].next_at == before
    assert bot.optimisation.policy.revision == revision
    if reason in ("manual", "busy", "lost"):
        assert client.post(URL + "/refresh").status_code == 409


def test_refuse_external_requests_and_recheck_after_read(client, monkeypatch):
    bot = client.app.state.bot
    revision = settings(client, [BUILD])["revision"]
    _later(bot)
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    for route in ("/refresh", "/run"):
        response = client.post(URL + route, headers={"origin": "http://ailleurs.invalid"}, json={"revision": revision})
        assert response.status_code == 403

    async def disable(instance):
        instance.optimisation.save(enabled=False, domains=[])
        return 3

    monkeypatch.setattr("app.optimisation_routes.refresh", disable)
    assert client.post(URL + "/run", json={"revision": revision}).status_code == 409
    assert not bot.scheduler.pending(BUILD)


def test_interrupted_read_keeps_prices_and_does_not_schedule(client, monkeypatch):
    bot = client.app.state.bot
    revision = settings(client, [BUILD])["revision"]
    _later(bot)
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    monkeypatch.setattr(bot.supervisor, "scan_locked", AsyncMock(side_effect=Interrupted("détail confidentiel")))
    previous = time.time() - 1500
    bot.optimisation.readings.at = previous
    answer = client.post(URL + "/run", json={"revision": revision})
    assert answer.status_code == 409 and "confidentiel" not in answer.text
    assert not bot.scheduler.pending(BUILD)
    data = client.get(URL).json()
    assert not data["reading"] and data["cards_at"] == previous
    assert "Relecture interrompue" in " ".join(data["warnings"])


@pytest.mark.parametrize("issue", ["missing", "duplicate", "mismatch", "unreadable"])
def test_incomplete_refresh_keeps_the_previous_prices_and_no_wakeup(client, monkeypatch, issue):
    bot = client.app.state.bot
    revision = settings(client, [BUILD])["revision"]
    _later(bot)
    record(bot, colony(NORTH), colony(SOUTH))
    bot.roi.set({NORTH: {IRON: {"level": 29, "costs": {"fer": 300, "cristal": 200}}}})
    previous = bot.roi.get()
    rows = bot.inventory.get()["planets"]
    if issue == "missing":
        rows.pop()
    if issue == "duplicate":
        rows[1] = rows[0]
    if issue == "mismatch":
        rows[0]["coords"] = "X00 00 00"

    async def collect(instance, name, prices):
        if issue != "unreadable":
            prices.cards[IRON] = {"level": 29, "costs": {"fer": 250, "cristal": 150}}

    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    monkeypatch.setattr(bot.supervisor, "scan_locked", AsyncMock(return_value=bot.supervisor.scan_summary()))
    monkeypatch.setattr("app.optimisation_read._buildings", collect)
    monkeypatch.setattr("app.optimisation_read._research", AsyncMock(return_value=None))
    monkeypatch.setattr("app.optimisation_read._population", AsyncMock(return_value=None))
    monkeypatch.setattr(bot.inventory_reader, "update", AsyncMock(return_value=rows))
    assert client.post(URL + "/run", json={"revision": revision}).status_code == 409
    assert not bot.scheduler.pending(BUILD) and bot.roi.get() == previous
    assert not bot.optimisation.readings.at and not bot.optimisation.readings.progress

"""Le pilote agit sans activer les listes et sans emprunter leurs réglages."""

import time
from collections import Counter
from datetime import datetime

import pytest

from app.fleet_funding import Offer
from app.optimisation_control import OptimisationControl
from app.optimisation_fleet import Route, fastest, local_delay, reserve
from app.optimisation_pass import suspend
from app.planets import Interrupted
from app.planning import TIMEZONE, state
from tests.test_optimisation import colony, record
from tests.test_optimisation_pilot import ARMY, BUILD, DOMAINS, EAST, LAB, NORTH, SOUTH, URL, order, settings


def test_pilot_owns_clock_and_keeps_standalone_settings(client):
    bot = client.app.state.bot
    scheduler = bot.scheduler
    scheduler._on = True
    before = scheduler.store.get(BUILD)
    assert not before["enabled"]
    response = client.put(URL + "/settings", json={
        "revision": 0, "enabled": True, "domains": DOMAINS, "interval_minutes": 17,
        "start": "00:00", "end": "00:00", "fleet": True, "max_trips": 3,
    })
    assert response.status_code == 200
    for domain in DOMAINS:
        assert scheduler._enabled(domain) and scheduler._draw_delay(domain) == 1020
    assert scheduler._due().id in DOMAINS
    assert scheduler.store.get(BUILD) == before
    scheduler.update(BUILD, {"enabled": False, "min_minutes": 1, "max_minutes": 2})
    assert scheduler._draw_delay(BUILD) == 1020 and scheduler._enabled(BUILD)
    suspend(bot, BUILD)
    assert not scheduler._enabled(BUILD) and scheduler._enabled(LAB)
    assert not scheduler.store.get(BUILD)["enabled"]
    settings(client, [], False)
    assert scheduler._due() is None


def test_pilot_planning_and_legacy_migration(client, tmp_path):
    bot = client.app.state.bot
    saved = tmp_path / "optimisation.json"
    saved.write_text('{"revision":7,"enabled":true,"domains":["constructions","populations"]}')
    bot.scheduler.update(BUILD, {"enabled": True, "min_minutes": 4, "max_minutes": 8})
    control = OptimisationControl(str(tmp_path))
    control.migrate(bot.scheduler.store)
    assert control.active(BUILD) and not control.active(ARMY) and not control.policy.fleet
    assert control.manages(ARMY)
    control.save(start="22:00", end="05:30")
    schedule = OptimisationControl(str(tmp_path)).policy.schedule()
    for hour, inside in ((2, True), (10, False), (22, True)):
        assert state(schedule, datetime(2026, 12, 31, hour, tzinfo=TIMEZONE))["active"] is inside


@pytest.mark.parametrize("change", [{"interval_minutes": 0}, {"start": "27:30"}, {"end": "12"},
                                     {"fleet": "PILLARS"}, {"max_trips": 0}, {"max_trips": 101}])
def test_invalid_pilot_options_rejected(client, change):
    payload = {"enabled": True, "domains": [BUILD], "revision": 0}
    assert client.put(URL + "/settings", json=payload | change).status_code == 422


def test_snapshot_independent_of_other_lists_and_switches(client, monkeypatch):
    bot = client.app.state.bot
    record(bot, colony("A"), colony("B"))
    settings(client)

    def forbidden(*args):
        pytest.fail("Lecture des réglages de la fonctionnalité séparée")

    for store in (bot.constructions, bot.transports, bot.populations, bot.researches, bot.explorations, bot.minings):
        monkeypatch.setattr(store, "get", forbidden)
    plan = client.get(URL).json()
    assert plan["research"]["planet"] and len(plan["planets"]) == 2
    assert all(not flag for flag in plan["control"]["features"].values())


def test_faster_routes_protect_other_projects_and_require_enough_slots():
    row = {"name": EAST, "building": {"cost": {"fer": 40}}, "army": {"cost": {"fer": 10}}}
    study = {"planet": EAST, "cost": {"fer": 5}}
    keep = reserve(row, study, set(DOMAINS))
    assert keep == {"Fer": 55}
    routes = {
        EAST: Route(["Transporteur III"], 70, Offer(Counter(Fer=100), keep, 100)),
        SOUTH: Route(["Transporteur II"], 30, Offer(Counter(Fer=40), Counter(), 40)),
    }
    assert fastest(routes, Counter(Fer=30), 1, 1000) == {SOUTH: {"Fer": 30}}
    assert not fastest(routes, Counter(Fer=75), 1, 1000)
    assert not fastest(routes, Counter(Fer=90), 2, 1000)
    assert not fastest(routes, Counter(Fer=75), 2, 15)
    assert fastest(routes, Counter(Fer=75), 2, 1000)[EAST]["Fer"] <= 45
    assert local_delay(Counter(Fer=60), {"fer": 3600}, {"Fer": 3}) == 20


def _pilot_game(c, game):
    bot = c.app.state.bot
    game.set_exp(units={"1": {"FLEET": {"Transporteur II": 3}}})
    game.set_stocks(2, Fer=70_000_000, Cristal=40_000_000)
    c.post("/api/planets/scan").raise_for_status()
    c.post("/api/constructions/inventory/refresh").raise_for_status()
    bot.transports.replace({"enabled": True, "method": "PILLARS", "donors": [SOUTH]})
    settings(c, [BUILD])
    order(c, BUILD, NORTH, "mine-de-fer", 41).raise_for_status()
    bot.scheduler._on = True
    return bot


def test_fleet_only_then_no_duplicate_and_build_on_receipt(game_client, game):
    c = game_client
    bot = _pilot_game(c, game)
    separate = bot.transports.get()
    assert not bot.scheduler.store.get(BUILD)["enabled"]
    assert c.portal.call(bot.scheduler.step)
    flights = [a for a in game.actions() if a["kind"] == "transport"]
    row = c.get(URL).json()["planets"][0]
    assert len(flights) == 1, (row, bot.scheduler._runtime[BUILD].last_result)
    assert flights[0]["method"] == "FLEET" and flights[0]["planet"] == EAST
    assert flights[0]["units"] == {"Transporteur II": 2}
    assert flights[0]["cargo"] == {"Fer": 143_765_000, "Cristal": 28_081_000}
    assert row["building"]["status"] == "Transport en cours"
    assert row["delivery"]["shipments"][0]["donor"] == EAST
    assert NORTH in bot.optimisation.priorities()
    assert "départ(s)" not in c.portal.call(bot.builder.run_pass)
    assert len([a for a in game.actions() if a["kind"] == "transport"]) == 1
    assert c.get(URL).json()["planets"][0]["delivery"]["shipments"][0]["donor"] == EAST
    game.set_stocks(0, Fer=201_765_000, Cristal=50_441_000)
    c.portal.call(bot._page.reload)
    bot.transporter.trips.arrivals[NORTH] = time.time() - 1
    bot.builder._states[NORTH]["wait"] = time.time() - 1
    result = c.portal.call(bot.builder.run_pass)
    builds = [a for a in game.actions() if a["kind"] == "building" and a["planet"] == NORTH]
    snapshot = c.get(URL).json()
    assert [a["name"] for a in builds] == ["Mine de Fer"], (result, snapshot["planets"][0], snapshot["warnings"])
    assert not bot.optimisation.priorities() and not bot.transporter.bookings
    assert bot.transports.get() == separate and not bot.constructions.get()["queue"]


def test_no_flight_with_small_hangar_or_missing_transporter(game_client, game):
    bot = _pilot_game(game_client, game)
    game.set_caps(0, Fer=100_000_000)
    game_client.portal.call(bot.builder.run_pass)
    assert "hangars" in bot.optimisation.deliveries[NORTH]["message"]
    game.set_caps(0, Fer=1e12)
    game.set_exp(units={"1": {"FLEET": {"Transporteur II": 0}}})
    game_client.portal.call(bot.builder.run_pass)
    assert not any(a["kind"] == "transport" for a in game.actions())
    assert "Aucun surplus" in bot.optimisation.deliveries[NORTH]["message"]


def test_stop_after_composition_blocks_spending(client, monkeypatch):
    bot = client.app.state.bot
    record(bot, colony(NORTH), colony(EAST))
    settings(client, [BUILD])
    bot.scheduler._on = True
    fleet = bot.optimisation_fleet
    fleet.begin_pass(client.get(URL).json(), bot.optimisation.policy.revision)
    fleet._travel, fleet.deadline = 60, time.time() + 2000

    async def room(target):
        return 2, ""

    async def left(planet):
        return False

    async def confirm(coords):
        bot.optimisation.save(fleet=False)
        return True

    monkeypatch.setattr(fleet, "_room", room)
    monkeypatch.setattr(fleet, "_left_planet", left)
    monkeypatch.setattr(fleet, "_target_set", confirm)
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    with pytest.raises(Interrupted):
        client.portal.call(fleet._check_departure, EAST, NORTH, ("mine-de-fer", 30), {})
    assert not bot.transporter.bookings

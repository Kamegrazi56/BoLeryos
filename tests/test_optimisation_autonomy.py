"""Le pilote agit sans activer les listes et sans emprunter leurs réglages."""

import json
import time
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app.fleet_funding import Offer
from app.optimisation_control import OptimisationControl
from app.optimisation_fleet import Route, fastest, local_delay, reserve
from app.optimisation_pass import suspend
from app.planets import Interrupted
from tests.test_optimisation import colony, record
from tests.test_optimisation_pilot import ARMY, BUILD, DOMAINS, EAST, LAB, NORTH, SOUTH, URL, order, settings


def switch_domain(client: TestClient, domain: str, enabled: bool) -> dict:
    revision = client.app.state.bot.optimisation.policy.revision
    response = client.put(f"{URL}/domains/{domain}", json={"revision": revision, "enabled": enabled})
    response.raise_for_status()
    return response.json()


@pytest.mark.parametrize("domain", DOMAINS)
def test_domain_switch_takes_only_its_list_and_never_restarts_it(client: TestClient, domain: str) -> None:
    bot = client.app.state.bot
    scheduler = bot.scheduler
    for fid in DOMAINS:
        scheduler.update(fid, {"enabled": True, "min_minutes": 5, "max_minutes": 20})
    other_due = {k: scheduler._runtime[k].next_at for k in DOMAINS if k != domain}
    for on in (True, False):
        state = switch_domain(client, domain, on)
        assert state["enabled"] is on and state["domains"] == ([domain] if on else [])
        assert state["features"] == {k: k != domain for k in DOMAINS}
        assert scheduler._enabled(domain) is on
        assert (scheduler._runtime[domain].next_at is not None) is on
        assert scheduler.store.get(domain)["min_minutes"] == 5
        assert scheduler.store.get(domain)["max_minutes"] == 20
        assert all(scheduler._runtime[k].next_at == due for k, due in other_due.items())
        assert switch_domain(client, domain, on)["revision"] == state["revision"]


def test_partial_pilot_keeps_pauses_options_and_priorities_across_restart(make_client, tmp_path) -> None:
    (tmp_path / "preferences.json").write_text("{}")
    with make_client(data_dir=str(tmp_path)) as client:
        bot = client.app.state.bot
        record(bot, colony("A"))
        client.put(URL + "/settings", json={"enabled": True, "revision": 0, "fleet": False,
                                           "interval_minutes": 60, "max_trips": 4}).raise_for_status()
        order(client, BUILD, "A", "hangar-de-fer", 13).raise_for_status()
        suspend(bot, LAB)
        due = bot.scheduler._runtime[ARMY].next_at
        state = switch_domain(client, BUILD, False)
        assert state["domains"] == [LAB, ARMY] and state["suspended"] == [LAB]
        assert not bot.scheduler._enabled(LAB) and bot.scheduler._runtime[ARMY].next_at == due
        assert not bot.optimisation.priorities() and len(state["orders"]) == 1
        assert not state["fleet"] and state["interval_minutes"] == 60 and state["max_trips"] == 4
    with make_client(data_dir=str(tmp_path)) as client:
        bot = client.app.state.bot
        assert bot.optimisation.active(ARMY) and not bot.optimisation.active(LAB)
        assert not bot.optimisation.active(BUILD)
        switch_domain(client, BUILD, True)
        assert set(bot.optimisation.priorities()) == {"A"}
        assert not bot.optimisation.active(LAB)
        assert switch_domain(client, LAB, True)["suspended"] == []
        assert all(bot.optimisation.active(k) for k in DOMAINS)


def test_single_domain_rejects_invalid_stale_and_unwritable_switches(client: TestClient, monkeypatch) -> None:
    bot = client.app.state.bot
    path = f"{URL}/domains/{BUILD}"
    body = {"enabled": True, "revision": 0}
    bot.scheduler.update(BUILD, {"enabled": True, "min_minutes": 1, "max_minutes": 2})
    assert client.put(path, headers={"origin": "http://ailleurs.invalid"}, json=body).status_code == 403
    assert client.put(URL + "/domains/ships", json=body).status_code == 422
    for patch in ({"enabled": 1}, {"fleet": True}, {"domains": DOMAINS}, {"suspended": []}):
        assert client.put(path, json=body | patch).status_code == 422
    state = switch_domain(client, ARMY, True)
    assert client.put(path, json=body).status_code == 409

    def fail(**changes) -> None:
        raise OSError("Disque plein")

    monkeypatch.setattr(bot.optimisation, "save", fail)
    assert client.put(path, json=body | {"revision": state["revision"]}).status_code == 503
    assert client.get(URL).json()["control"] == state
    assert bot.scheduler.store.get(BUILD)["enabled"] and bot.optimisation.active(ARMY)


def test_only_the_remaining_domain_can_spend_on_the_fake_game(game_client: TestClient, game) -> None:
    bot = game_client.app.state.bot
    game_client.post("/api/planets/scan").raise_for_status()
    game_client.post("/api/constructions/inventory/refresh").raise_for_status()
    for domain, planet, item, target in [(BUILD, NORTH, "centrale-energetique", 28),
                                         (LAB, EAST, "technologie-energie", 21),
                                         (ARMY, SOUTH, "ingenieur", 7)]:
        switch_domain(game_client, domain, True)
        order(game_client, domain, planet, item, target).raise_for_status()
    switch_domain(game_client, BUILD, False)
    switch_domain(game_client, ARMY, False)
    assert game.actions() == [] and set(bot.optimisation.priorities()) == {EAST}
    bot.scheduler._on = True
    assert game_client.portal.call(bot.scheduler.step)
    assert [(a["planet"], a["name"]) for a in game.actions()] == [(EAST, "Technologie Énergie")]
    switch_domain(game_client, LAB, False)
    assert bot.scheduler._due() is None
    switch_domain(game_client, ARMY, True)
    assert game_client.portal.call(bot.scheduler.step)
    # La priorité sur Strate ne prive pas les deux autres planètes de leur recrutement.
    recruits = game.actions()[1:]
    assert all(a["kind"] == "production" for a in recruits)
    assert Counter(a["planet"] for a in recruits) == Counter([NORTH, EAST, SOUTH])
    assert [(a["name"], a["qty"]) for a in recruits if a["planet"] == SOUTH] == [("Ingénieur", 7)]


def test_pilot_owns_clock_and_keeps_standalone_settings(client):
    bot = client.app.state.bot
    scheduler = bot.scheduler
    scheduler._on = True
    before = scheduler.store.get(BUILD)
    assert not before["enabled"]
    response = client.put(URL + "/settings", json={
        "revision": 0, "enabled": True, "domains": DOMAINS, "interval_minutes": 17,
        "fleet": True, "max_trips": 3,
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
    assert not bot.scheduler.store.get(BUILD)["enabled"]
    assert bot.scheduler.store.get(BUILD)["max_minutes"] == 8
    assert OptimisationControl(str(tmp_path)).policy == control.policy


def test_only_general_planning_applies_even_after_upgrade(client, tmp_path):
    bot = client.app.state.bot
    saved = tmp_path / "optimisation.json"
    saved.write_text(json.dumps({"revision": 8, "enabled": True, "domains": DOMAINS,
                                 "interval_minutes": 13, "start": "22:00", "end": "05:30",
                                 "fleet": False, "suspended": [ARMY]}))
    bot.scheduler.update(BUILD, {"enabled": True, "min_minutes": 2, "max_minutes": 6, "ignore_planning": True})
    bot.optimisation = OptimisationControl(str(tmp_path))
    bot.optimisation.migrate(bot.scheduler.store)
    bot.scheduler._on = True
    info = client.get(URL).json()["control"]
    assert info["suspended"] == [ARMY] and not info["features"][BUILD] and not info["fleet"]
    assert info["interval_minutes"] == 13 and not {"start", "end"}.intersection(json.loads(saved.read_text()))
    assert not bot.feature_pause(BUILD) and bot.feature_resume_in(BUILD) == 0
    bot.planning.replace({"enabled": True, "days": {}})
    assert bot.feature_pause(BUILD) and bot.feature_resume_in(BUILD) is None
    assert bot.scheduler._due() is None
    bot.planning.replace({"enabled": False})
    assert bot.scheduler.store.get(BUILD)["ignore_planning"] and not bot.feature_pause(BUILD)
    assert bot.optimisation.active(BUILD) and not bot.optimisation.active(ARMY)


def test_upgrade_preserves_partial_pilot_until_full_activation(client, tmp_path):
    bot = client.app.state.bot
    saved = tmp_path / "optimisation.json"
    saved.write_text(json.dumps({"revision": 14, "enabled": True, "domains": [BUILD, ARMY],
                                 "interval_minutes": 10, "start": "00:00", "end": "00:00",
                                 "fleet": False, "max_trips": 2, "orders": [], "suspended": []}))
    bot.optimisation = OptimisationControl(str(tmp_path))
    bot.optimisation.migrate(bot.scheduler.store)
    control = client.get(URL).json()["control"]
    assert control["domains"] == [BUILD, ARMY] and not control["suspended"] and not control["fleet"]
    assert not bot.scheduler._enabled(LAB) and not any(control["features"].values())
    restarted = OptimisationControl(str(tmp_path))
    restarted.migrate(bot.scheduler.store)
    assert restarted.policy == bot.optimisation.policy
    result = client.put(URL + "/settings", json={"revision": control["revision"], "enabled": True}).json()
    assert result["domains"] == DOMAINS and not result["fleet"]


def test_global_switch_and_individual_takeovers_survive_restart(make_client, tmp_path):
    (tmp_path / "preferences.json").write_text("{}")
    with make_client(data_dir=str(tmp_path)) as client:
        bot = client.app.state.bot
        bot.constructions.replace({"queue": [{"building": "mine-de-fer", "level": 44}]})
        bot.researches.replace({"planet": NORTH, "queue": [{"research": "technologie-laser", "level": 29}]})
        bot.populations.replace({"queue": [{"population": "mineur", "mode": "fixed", "amount": 36}]})
        before = [s.get() for s in (bot.constructions, bot.researches, bot.populations)]
        timer = {"min_minutes": 5, "max_minutes": 15, "enabled": True}
        for fid in [*DOMAINS, "devices"]:
            client.put("/api/features/" + fid, json=timer).raise_for_status()
        body = {"enabled": True, "revision": 0}
        pilot = client.put(URL + "/settings", json=body).json()
        assert pilot["domains"] == DOMAINS and not any(pilot["features"].values())
        assert bot.scheduler.store.get("devices")["enabled"]
        next_lab = bot.scheduler._runtime[LAB].next_at
        client.put("/api/features/" + BUILD, json={"enabled": True}).raise_for_status()
        assert bot.scheduler._runtime[LAB].next_at == next_lab
        assert client.put(URL + "/settings", json=body | {"revision": pilot["revision"]}).status_code == 409
    with make_client(data_dir=str(tmp_path)) as client:
        bot = client.app.state.bot
        assert [s.get() for s in (bot.constructions, bot.researches, bot.populations)] == before
        assert bot.optimisation.policy.domains == [LAB, ARMY]
        assert bot.scheduler.store.get(BUILD)["enabled"] and bot.scheduler.store.get(BUILD)["max_minutes"] == 15
        for fid in [LAB, ARMY]:
            assert bot.optimisation.active(fid) and not bot.scheduler.store.get(fid)["enabled"]
            client.put("/api/features/" + fid, json={"enabled": True}).raise_for_status()
        assert not bot.optimisation.policy.enabled and not bot.optimisation.policy.domains
        assert all(bot.scheduler.store.get(fid)["enabled"] for fid in DOMAINS)


def test_manual_switch_keeps_other_priorities_and_off_does_not_restart_lists(client):
    bot = client.app.state.bot
    record(bot, colony("A"), colony("B"))
    settings(client)
    order(client, BUILD, "A", "hangar-de-fer", 13).raise_for_status()
    order(client, LAB, "B", "technologie-energie", 16).raise_for_status()
    client.put("/api/features/" + BUILD, json={"enabled": True}).raise_for_status()
    assert set(bot.optimisation.priorities()) == {"B"}
    assert len(bot.optimisation.policy.orders) == 2
    assert bot.scheduler.store.get(BUILD)["min_minutes"] == bot.optimisation.policy.interval_minutes
    client.put("/api/optimisation/settings", json={
        "enabled": False, "revision": bot.optimisation.policy.revision}).raise_for_status()
    assert bot.scheduler._enabled(BUILD) and not bot.scheduler._enabled(LAB) and not bot.scheduler._enabled(ARMY)
    assert not bot.optimisation.priorities()
    settings(client)
    assert set(bot.optimisation.priorities()) == {"A", "B"}
    assert not bot.scheduler.store.get(BUILD)["enabled"]


def test_settings_edits_do_not_take_over_or_resume_and_failed_switch_is_safe(client, monkeypatch):
    bot = client.app.state.bot
    settings(client)
    bot.optimisation.suspend(ARMY)
    client.put("/api/features/" + BUILD, json={"min_minutes": 8, "max_minutes": 20}).raise_for_status()
    assert bot.optimisation.active(BUILD)
    data = {"revision": bot.optimisation.policy.revision, "fleet": False, "interval_minutes": 31}
    assert client.patch(URL + "/settings", json=data | {"enabled": True}).status_code == 422
    assert client.patch(URL + "/settings", json=data, headers={"origin": "http://ailleurs.invalid"}).status_code == 403
    client.patch(URL + "/settings", json=data).raise_for_status()
    assert not bot.optimisation.active(ARMY) and bot.scheduler._draw_delay(BUILD) == 1860
    assert client.patch(URL + "/settings", json=data).status_code == 409
    api = "/api/features/" + BUILD
    assert client.put(api, json={"enabled": True, "min_minutes": 30}).status_code == 422
    assert bot.optimisation.active(BUILD) and not bot.scheduler.store.get(BUILD)["enabled"]

    def fail(**changes):
        raise OSError("Disque plein")

    monkeypatch.setattr(bot.optimisation, "save", fail)
    assert client.put(api, json={"enabled": True}).status_code == 422
    assert bot.optimisation.active(BUILD) and not bot.scheduler.store.get(BUILD)["enabled"]


def test_saved_list_is_restored_if_pilot_cannot_be_saved(make_client, tmp_path, monkeypatch):
    (tmp_path / "preferences.json").write_text("{}")
    with make_client(data_dir=str(tmp_path)) as client:
        bot = client.app.state.bot
        bot.scheduler.update(BUILD, {"enabled": True, "min_minutes": 1, "max_minutes": 2})

        def fail(policy):
            raise OSError("Disque plein")

        monkeypatch.setattr(bot.optimisation, "_write", fail)
        assert client.put(URL + "/settings", json={"enabled": True, "revision": 0}).status_code == 503
        assert not bot.optimisation.policy.enabled and bot.scheduler.store.get(BUILD)["enabled"]
    with make_client(data_dir=str(tmp_path)) as client:
        assert client.app.state.bot.scheduler.store.get(BUILD)["enabled"]
        assert not client.app.state.bot.optimisation.policy.enabled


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
    game.set_exp(units={"1": {"FLEET": {"Transporteur II": 3}}},
                 fleet_models={"Transporteur II": {"kind": "Civil", "capacity": 100_000_000}})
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

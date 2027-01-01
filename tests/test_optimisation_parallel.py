"""Le chantier et la formation d'une planète se partagent seulement son solde réel."""

import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.api_engine import BUILDING_IDS, UNIT_IDS, inventory_planets
from app.builder import Card
from app.optimisation import Activity, advise
from app.optimisation_control import OptimisationControl, Order
from app.optimisation_pass import Deferred, Payment, _launch
from app.optimisation_points import forecast
from app.optimisation_rules import ENERGY, HOURS, IRON, LAB, RESOURCES, SOLAR, Advice, price
from app.planets import PlanetInfo
from app.recruiter import PopCard
from tests.test_optimisation import TECH, colony, record
from tests.test_optimisation_pilot import ARMY, BUILD, DOMAINS, EAST, LAB as RESEARCH, NORTH, URL, order, settings


@pytest.mark.parametrize("iron,crystal,owned,wanted,maximum,qty,total", [
    (189525, 107724, 185, 631, 5000, 631, (175935, 58645)),
    (235805, 447129, 4952, 786, 5000, 786, (219152, 73050)),
    (226840, 147958, 6534, 756, 5000, 756, (210787, 70262)),
    (1929314, 999525, 2022, 5000, 5000, 5000, (1394100, 464700)),
    (2586016, 1679860, 4063, 5000, 5000, 5000, (1394100, 464700)),
    (2586016, 1679860, 4063, 5000, 3000, 3000, (836460, 278820)),
])
def test_training_with_real_batch_rounding(game_client, game, iron, crystal, owned, wanted, maximum, qty, total):
    bot = game_client.app.state.bot
    game.set_stocks(0, Fer=iron, Cristal=crystal)
    game.set_prod(0, "Mineur", owned=owned, costs={"Fer": 278, "Cristal": 92},
                  rates={"Fer": 278.82, "Cristal": 92.94}, maximum=maximum)
    p = colony(NORTH)
    p.stock.update(fer=iron, cristal=crystal)
    p.units["mineur"] = owned
    p.building_end = time.time() + 97000
    row, = advise([p], TECH, Activity())["planets"]
    assert row["army"]["target"] == wanted and row["building"]["next"]
    revision = settings(game_client)["revision"]
    bot.scheduler._on = True
    payment = Payment(ARMY, revision, row | {"units": p.units}, row["army"], {}, time.time())
    assert game_client.portal.call(_launch, bot, payment)
    assert payment.total == {"Fer": total[0], "Cristal": total[1]}
    assert [(a["planet"], a["qty"]) for a in game.actions()] == [(NORTH, qty)]
    assert bot.recruiter._unconfirmed == 0


def test_active_jobs_are_local_deduplicated_and_not_reserved(client: TestClient) -> None:
    bot = client.app.state.bot
    a, b = colony(NORTH), colony(EAST)
    record(bot, a, b)
    settings(client)
    end = int((time.time() + 97_200) * 1000)
    mine = {"id": "mineFer", "type": "building", "finishTime": end}
    batch = {"id": "mineur", "type": "unit", "quantity": 3000, "finishTime": end - 7200000}
    raw = {"name": NORTH, "activeConstruction": [mine], "constructionQueue": [mine, batch],
           "buildings": {k: a.buildings[v] for k, v in BUILDING_IDS.items()},
           "groundUnits": {k: a.units[v] for k, v in UNIT_IDS.items() if v in a.units}}
    row, = inventory_planets({"planets": [raw]})
    assert len(row["jobs"]["building"]) == 1
    bot.inventory.set([row, {"name": EAST, "levels": b.buildings, "units": b.units}], "manuel", TECH)
    bot.inventory._data["read_at"] -= 600
    first, other = client.get(URL).json()["planets"]
    work, training = first["building"], first["army"]
    assert work["status"] == "Construction en cours" and work["until"] == end / 1000
    assert work["current"]["target"] == 30 and work["current"]["id"] == IRON
    assert (work["next"]["id"], work["next"]["target"]) != (IRON, 30)
    assert training["status"] == "Formation en cours" and training["until"] == end / 1000 - 7200
    assert training["current"]["target"] == 3000 and training["next"]["id"] == "mineur"
    assert all("cost" not in choice and choice["id"] is None for choice in (work, training))
    assert other["building"]["status"] == other["army"]["status"] == "Finançable"


def test_busy_planet_releases_even_a_future_building_priority() -> None:
    p = colony()
    p.stock = {"fer": 800_000, "cristal": 500_000, "ether": 0}
    p.priority = Order(domain=BUILD, planet=p.name, item=IRON, target=30)
    p.building_end = time.time() + 90000
    p.building_jobs = [{"id": SOLAR, "target": 33}]
    row, = advise([p], TECH, Activity())["planets"]
    assert row["building"]["next"]["id"] == IRON
    assert row["army"]["target"] == 2666 and row["army"]["status"] == "Finançable"
    p.building_end = None
    row, = advise([p], TECH, Activity())["planets"]
    assert row["building"]["status"] == "À financer" and row["army"]["status"] == "Réservé"


def test_missing_local_stock_does_not_stop_a_different_planet(client) -> None:
    bot, a, b = client.app.state.bot, colony(NORTH), colony(EAST)
    a.stock.pop("fer")
    record(bot, a, b)
    settings(client)
    first, other = client.get(URL).json()["planets"]
    assert not first["trusted"] and other["trusted"]
    assert other["building"]["status"] == other["army"]["status"] == "Finançable"


def test_training_preview_subtracts_the_batch_without_charging_it_again() -> None:
    p = colony()
    p.training = True
    p.training_jobs = [{"id": "mineur", "target": 2000}]
    p.request_units("mineur", p.units["mineur"] + 3000, "Renforts")
    row, = advise([p], TECH, Activity())["planets"]
    assert row["building"]["status"] == "Finançable"
    assert row["army"]["next"]["target"] == 1000 and not row["army"].get("cost")
    assert p.troops["mineur"][0] == 3000


def test_chosen_lab_is_persistent_and_never_switches_planets(client, tmp_path) -> None:
    bot = client.app.state.bot
    bot.optimisation = OptimisationControl(str(tmp_path))
    a, b = colony(NORTH), colony(EAST)
    record(bot, a, b)
    revision = settings(client, [RESEARCH])["revision"]
    path = URL + "/settings"
    assert client.patch(path, json={"revision": revision, "research_planet": "?"}).status_code == 409
    reply = client.patch(path, json={"revision": revision, "research_planet": EAST})
    assert reply.json()["research_planet"] == OptimisationControl(str(tmp_path)).policy.research_planet == EAST
    assert client.get(URL).json()["research"]["planet"] == EAST
    assert order(client, RESEARCH, NORTH, ENERGY, 16).status_code == 409
    b.buildings[LAB] = 0
    record(bot, a, b)
    assert not client.get(URL).json()["research"]["id"]
    record(bot, a)
    assert not client.get(URL).json()["research"]["id"]
    assert client.patch(path, json={"revision": revision, "research_planet": ""}).status_code == 409


def test_research_uses_only_the_chosen_planet_on_the_fake_game(game_client, game) -> None:
    bot = game_client.app.state.bot
    game_client.post("/api/planets/scan").raise_for_status()
    game_client.post("/api/constructions/inventory/refresh").raise_for_status()
    revision = settings(game_client, [RESEARCH])["revision"]
    game_client.patch(URL + "/settings", json={"revision": revision, "research_planet": EAST}).raise_for_status()
    bot.scheduler._on = True
    assert game_client.portal.call(bot.scheduler.step)
    assert [(a["planet"], a["kind"]) for a in game.actions()] == [(EAST, "research")]
    assert not game_client.portal.call(bot.scheduler.step)


def test_schedule_reorders_only_the_active_domains(client) -> None:
    bot = client.app.state.bot
    settings(client)
    other = [k for k in bot.scheduler.store.order if k not in DOMAINS]
    original = [RESEARCH, other[0], ARMY, BUILD, *other[1:]]
    bot.scheduler.store.set_order(original)
    bot.scheduler._on = True
    assert bot.scheduler._order() == [BUILD, other[0], ARMY, RESEARCH, *other[1:]]
    for fid in (BUILD, ARMY, RESEARCH):
        assert bot.scheduler._due().id == fid
        bot.scheduler._runtime[fid].next_at = bot.scheduler._clock() + 3600
    assert bot.scheduler.store.order == original


@pytest.mark.parametrize(("domain", "kind"), [(BUILD, "building"), (ARMY, "unit")])
def test_next_control_follows_completion_of_a_busy_queue(client, monkeypatch, domain, kind) -> None:
    bot, p = client.app.state.bot, colony()
    settings(client, [domain])
    bot.scheduler._on = True
    row = {"name": p.name, "units": p.units, "levels": p.buildings, "stocks": p.stock,
           "queue_ends": {kind: time.time() + 120}}
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    scan = AsyncMock(return_value=[PlanetInfo(p.name, "", tuple(p.stock.values()), "api")])
    monkeypatch.setattr(bot.engine, "scan_planets", scan)
    monkeypatch.setattr(bot.engine, "read_inventory", AsyncMock(return_value=([row], TECH)))
    launch = AsyncMock()
    monkeypatch.setattr("app.optimisation_pass._launch", launch)
    assert client.portal.call(bot.scheduler.step)
    assert 115 < bot.scheduler._runtime[domain].next_at - bot.scheduler._clock() < 175
    launch.assert_not_awaited()


def test_seven_days_count_only_completed_work_and_reinvestable_production() -> None:
    p = colony()
    choice = p.construction(IRON, "")
    p.cards[IRON] = {"duration_s": 169 * 3600, "level": 29}
    assert forecast(p, TECH, p.stock, choice).direct == 0 and HOURS == 168
    assert advise([p], TECH, Activity())["planets"][0]["building"]["id"] != IRON
    p.cards[IRON]["duration_s"] = 168 * 3600
    at_end = forecast(p, TECH, p.stock, choice)
    assert at_end.direct > 0 and at_end.potential == 0
    p.cards[IRON]["duration_s"] = 24 * 3600
    early = forecast(p, TECH, p.stock, choice)
    assert early.direct == at_end.direct and early.potential > 0
    p.cards["mineur"] = {"duration_s": 200}
    assert advise([p], TECH, Activity())["planets"][0]["army"]["id"] == "ingenieur"
    lot = Advice("mineur", 5000, "", price("mineur", quantity=5000))
    assert forecast(p, TECH, p.stock, lot).direct == 0


def test_long_research_loses_to_one_completing_this_week() -> None:
    p = colony()
    activity = Activity(slots_full=True, managed=frozenset({RESEARCH}), research_planet=p.name)
    key = "ordinateur-quantique"
    assert advise([p], TECH, activity)["research"]["id"] == key
    p.cards[key] = {"duration_s": 7 * 86400 + 1, "level": TECH[key]}
    alternative = advise([p], TECH, activity)["research"]
    assert alternative["id"] != key and alternative["points_7d"] > 0


def test_population_budget_has_priority_over_the_research_at_the_last_click(client, monkeypatch) -> None:
    bot = client.app.state.bot
    revision = settings(client)["revision"]
    bot.scheduler._on = True
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    runner = bot.researcher
    card = Card({"name": "Technologie Énergie", "level": 15, "disabled": False, "duration": "1 min",
                 "costs": {"Fer": "200", "Cristal": "600", "Éther": "200"}})
    monkeypatch.setattr(runner, "_left_planet", AsyncMock(return_value=False))
    monkeypatch.setattr(runner, "_read_lab", AsyncMock(return_value={"technologie énergie": card}))
    monkeypatch.setattr("app.optimisation_pass.read_queue_end", AsyncMock(return_value=None))
    monkeypatch.setattr(type(runner), "page", property(lambda self: None))
    stock = {"fer": 1000, "cristal": 999, "ether": 1000}
    monkeypatch.setattr(runner, "_stocks", AsyncMock(return_value=stock))
    study = {"planet": NORTH, "id": ENERGY, "target": 16, "cost": dict.fromkeys(RESOURCES, 1)}
    row = {"name": NORTH, "building": {"cost": {"cristal": 100}}, "army": {"cost": {"cristal": 300}},
           "stock": stock}
    payment = Payment(RESEARCH, revision, row, study, study, time.time())
    with pytest.raises(Deferred, match="ressources"):
        client.portal.call(payment.verify, runner)
    stock["cristal"] += 1
    client.portal.call(payment.verify, runner)


def test_last_check_respects_local_reserves_and_the_whole_training_queue(client, monkeypatch) -> None:
    bot = client.app.state.bot
    bot.scheduler._on = True
    revision = settings(client)["revision"]
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    runner = bot.recruiter
    monkeypatch.setattr(runner, "_left_planet", AsyncMock(return_value=False))
    stocks = dict.fromkeys(RESOURCES, 2000)
    monkeypatch.setattr(runner, "_stocks", AsyncMock(return_value=stocks))
    card = PopCard("Mineur", 0, 0, {"Fer": 1001, "Cristal": 300}, 1, True, quantity=3)
    monkeypatch.setattr(runner, "_read_pop_cards", AsyncMock(return_value={"mineur": card}))
    choice = {"id": "mineur", "target": 5, "cost": {"fer": 1500, "cristal": 500}}
    row = {"name": NORTH, "building": {"cost": {"fer": 1000}}, "units": {"mineur": 0}, "stock": stocks}
    payment = Payment(ARMY, revision, row, choice, {}, time.time())
    unit = {"Fer": 300, "Cristal": 100}
    with pytest.raises(Deferred, match="ressources"):
        client.portal.call(payment.verify, runner, 3, unit)
    row["building"] = {"next": {"cost": {"fer": 1000}}}
    client.portal.call(payment.verify, runner, 3, unit)
    card.queue_busy = True
    with pytest.raises(Deferred, match="file"):
        client.portal.call(payment.verify, runner, 3, unit)

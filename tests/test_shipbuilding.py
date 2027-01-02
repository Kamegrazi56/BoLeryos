"""Le nouveau chantier sur le faux jeu, du relevé à la confirmation des lots."""

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from time import time
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import Error as BrowserError
from pydantic import ValidationError

from app import builder, quantity_pass
from app.features import FEATURES, FeatureStore
from app.fleet_calculator import SCAN
from app.inventory import InventoryStore
from app.planets import GameUiError
from app.shipbuilding import AssemblyChange, Change, WorkshopStore, YardReport
from tests.test_fleet_calculator import MODULE
from tests.test_shipyard import CONCORDE, EGIDE, STRATE, _made

API = "/api/shipbuilding"
MODEL = {"id": "anode", "name": "Anode", "role": "military", "hull": "infra_chasseur",
         "crew": {"pilote": 3, "technicien": 1, "soldat": 2}, "cost": [410152, 100311, 95959],
         "parts": {"infra_chasseur": 1, "weapon_laser": 2}}
OTHER = {"id": "autre", "name": "Transpo civil cuir", "role": "civil", "hull": "infra_chasseur",
         "crew": {"pilote": 2}, "cost": [406248, 99357, 95046], "parts": {"infra_chasseur": 1}}
REPORT = {"models": [MODEL, OTHER], "components": [
    {"id": "infra_chasseur", "name": "Chasseur", "cost": [431, 86, 43]},
    {"id": "weapon_laser", "name": "Canon laser", "cost": [431, 86, 0]},
], "active": CONCORDE, "globalPct": 0, "planets": [
    {"name": name, "coords": addr, "localPct": pct, "staff": {"pilote": 14, "technicien": 11, "soldat": 10},
     "dock": {"anode": 2, "autre": 2} if name == CONCORDE else {}}
    for name, addr, pct in [(CONCORDE, "Z25 95 16", 0), (EGIDE, "M69 38 06", 5), (STRATE, "R59 75 43", 0)]
]}
LINE = {"model": "anode", "planet": CONCORDE, "qty": 2, "mode": "ship"}


def fake_report(bot, monkeypatch, report=REPORT):
    original = bot._page.evaluate

    async def evaluate(script, *args, **kwargs):
        if script == SCAN and args == ("workshop",):
            if isinstance(report, Exception):
                raise report
            return report
        return await original(script, *args, **kwargs)

    monkeypatch.setattr(bot._page, "evaluate", evaluate)


@pytest.fixture
def yard_page(game_client):
    bot = game_client.app.state.bot
    page = bot._page

    async def prepare():
        module = MODULE.replace('id:"hangar"', 'id:"weapon_laser"').replace("Hangar léger", "Canon laser")
        await page.route("**/assets/useGameStore-yard.js",
                         lambda route: route.fulfill(content_type="text/javascript", body=module))
        await page.evaluate("""async report => {
          const model = {id:"anode", name:"Anode", role:"military", stats:{crewReq:{pilote:3,soldat:2},
            cost:{fer:410152,cristal:100311,ether:95959}}, components:{infra:"infra_chasseur",
            weapon:{id:"weapon_laser",count:2},shield:{count:0}}};
          window.fleetState = {activePlanetId:1,reductions:{shipyard:{costReductionPct:10}},
            planets:report.planets.map((p,i)=>({id:i+1,name:p.name,spatialLocation:{address:p.coords},
              percent:p.localPct, groundUnits:p.staff, ships:{anode:i+1},shipModels:[structuredClone(model)]}))};
          await import("/assets/useGameStore-yard.js");
        }""", REPORT)

    game_client.portal.call(prepare)
    return page


def test_scan_reads_game_formulas_and_dock_for_every_planet(game_client, game, yard_page):
    page = yard_page
    data = game_client.post(API + "/scan").json()
    report = data["report"]
    assert report["globalPct"] == 10 and report["planets"][1]["localPct"] == 5
    assert report["planets"][1]["staff"] == {"pilote": 14, "soldat": 10}
    assert [p["dock"]["anode"] for p in report["planets"]] == [1, 2, 3]
    assert report["models"][0]["parts"] == MODEL["parts"]
    assert report["models"][0]["crew"] == {"pilote": 3, "soldat": 2}
    assert game_client.get("/api/models").json()["known"] == ["Anode"]
    assert not game.actions()
    # Deux copies du même modèle ne doivent pas donner deux lots différents.
    weapon = "window.fleetState.planets[1].shipModels[0].components.weapon"
    game_client.portal.call(page.evaluate, weapon + ".count=3")
    conflict = game_client.post(API + "/scan")
    assert conflict.status_code == 502
    assert "contradictoires" in conflict.json()["detail"]
    assert game_client.get(API).json() == data
    game_client.portal.call(page.evaluate, weapon + ".count=2")
    game_client.portal.call(page.evaluate, "window.fleetState.planets[1].name='8-50-Concorde'")
    assert game_client.post(API + "/scan").status_code == 502
    assert game_client.get(API).json() == data


def test_scan_keeps_the_model_image_without_changing_the_order(game_client, game, yard_page):
    def scan_with(images):
        game_client.portal.call(yard_page.evaluate, """images => {
          window.fleetState.planets.forEach((p,i) => { p.shipModels[0].imageUrl = images[i]; });
        }""", images)
        result = game_client.post(API + "/scan")
        assert result.status_code == 200
        return result.json()["report"]["models"][0]["imageUrl"]

    assert scan_with([None, "/ships/default/ship-1.webp", ""]) == "https://aleryos.com/ships/default/ship-1.webp"
    order = add(game_client)
    chosen = "https://aleryos.com/ships/escadre/anode.webp"
    assert scan_with([chosen, "/ships/default/ship-1.webp", None]) == chosen
    custom = "https://i.ibb.co/Exemple1/Anode-II.png"
    assert scan_with([custom + "?test=prive#image", chosen, None]) == custom
    data = game_client.get(API).json()
    assert data["report"]["models"][0]["imageUrl"] == custom
    assert data["queue"] == [order] and not order["stale"]
    assert scan_with([{}, None, ""]) is None
    assert not game.actions()


@pytest.mark.parametrize(("source", "expected"), [
    ("ships/default/ship-2.webp", "https://aleryos.com/ships/default/ship-2.webp"),
    ("https://i.ibb.co/Exemple2/Anode-III.PNG", "https://i.ibb.co/Exemple2/Anode-III.PNG"),
])
def test_workshop_images_are_optional_and_persist_without_private_parameters(tmp_path, source, expected):
    store = WorkshopStore(str(tmp_path))
    data = store.read("univers-a")
    raw = deepcopy(REPORT)
    raw["models"][0]["imageUrl"] = source + "?test=confidentiel#essai"
    data.report = YardReport.model_validate(raw)
    store.save("univers-a", data)
    saved = WorkshopStore(str(tmp_path)).read("univers-a")
    assert saved.report.models[0].imageUrl == expected
    assert saved.report.models[1].imageUrl is None
    assert "confidentiel" not in next(tmp_path.glob("shipbuilding-*.json")).read_text()


@pytest.mark.parametrize("value", [
    None, 12, "javascript:alert(1)", "//ailleurs.invalid/ships/a.webp", "http://localhost/ships/a.webp",
    "https://aleryos.com.ailleurs.invalid/ships/a.png", "https://utilisateur@aleryos.com/ships/a.jpg",
    "/ships/../api/a.png", "/ships/%2e%2e/a.webp", "data:image/svg+xml,test", "/ships/a.html",
    "http://i.ibb.co/test/a.png", "//i.ibb.co/test/a.png", "https://ibb.co/test/a.png",
    "https://i.ibb.co.ailleurs.invalid/test/a.png", "https://i.ibb.co@ailleurs.invalid/test/a.png",
    "https://nom@i.ibb.co/test/a.png", "https://i.ibb.co:8080/test/a.png", "https://i.ibb.co/test/a.svg",
    "https://i.ibb.co/../a.png", "https://i.ibb.co/%2e%2e/a.png", "https://i.ibb.co/test/a.png.html",
])
def test_unusable_workshop_images_do_not_break_the_scan(value):
    raw = deepcopy(REPORT)
    raw["models"][0]["imageUrl"] = value
    report = YardReport.model_validate(raw, context={"scan": True})
    assert report.models[0].imageUrl is None


def test_scan_counts_only_whole_personnel_and_keeps_unknowns(game_client, game, yard_page):
    game_client.portal.call(yard_page.evaluate, """() => {
      const [first, second, third] = window.fleetState.planets;
      first.groundUnits.soldat = 10.875;
      second.groundUnits.soldat = 0.99;
      delete third.groundUnits.soldat;
    }""")
    response = game_client.post(API + "/scan")
    assert response.status_code == 200, response.text
    planets = response.json()["report"]["planets"]
    assert [p["staff"]["soldat"] for p in planets] == [10, 0, None]
    assert [p["dock"]["anode"] for p in planets] == [1, 2, 3]
    assert not game.actions()


def test_scan_distinguishes_zero_from_conflicting_crew(game_client, game, yard_page):
    crew = "window.fleetState.planets[1].shipModels[0].stats.crewReq"
    game_client.portal.call(yard_page.evaluate, crew + ".technicien=0")
    response = game_client.post(API + "/scan")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["report"]["models"][0]["crew"] == {"pilote": 3, "soldat": 2}
    game_client.portal.call(yard_page.evaluate, crew + ".technicien=1")
    conflict = game_client.post(API + "/scan")
    assert conflict.status_code == 502 and "contradictoires" in conflict.json()["detail"]
    assert game_client.get(API).json() == data
    assert not game.actions()


@pytest.mark.parametrize("engine", ["browser", "hybrid"])
def test_scan_completes_only_missing_staff_from_the_matching_planet(game_client, game, monkeypatch, engine):
    game.reset(empire_reversed=True, units={"1": {"Pilote": 17, "Technicien": 99},
                                          "2": {"Pilote": 0, "Technicien": 0, "Informaticien": 0}})
    bot = game_client.app.state.bot
    game_client.put("/api/preferences", json={"engine": engine}).raise_for_status()
    monkeypatch.setattr(bot.supervisor, "_scope", lambda: "univers-test")
    raw = deepcopy(REPORT)
    raw["models"][0]["crew"]["informaticien"] = 1
    raw["planets"][1]["staff"] = {"pilote": None, "technicien": 0, "soldat": 4}
    raw["planets"][2]["staff"] = {"pilote": None, "technicien": None, "soldat": None}
    if engine == "hybrid":
        # L'API omet les mêmes cases que le chantier. Seul le tableau du jeu confirme les zéros.
        state = {"planets": [{"name": p["name"], "spatialLocation": {"address": p["coords"]},
                              "groundUnits": p["staff"]} for p in raw["planets"]]}
        state["planets"][0]["groundUnits"] = {"informaticien": 5}
        monkeypatch.setattr(bot.api_engine, "state", AsyncMock(return_value=state))
    fake_report(bot, monkeypatch, raw)
    response = game_client.post(API + "/scan")
    assert response.status_code == 200
    first, second, third = response.json()["report"]["planets"]
    assert first["staff"]["pilote"] == 14
    assert first["staff"]["informaticien"] == (5 if engine == "hybrid" else 0)
    assert second["staff"] == {"pilote": 17, "technicien": 0, "informaticien": 0, "soldat": 4}
    assert third["staff"] == {"pilote": 0, "technicien": 0, "informaticien": 0, "soldat": None}
    assert raw["planets"][2]["staff"]["pilote"] is None
    refresh = AsyncMock(return_value=None)
    monkeypatch.setattr(bot.inventory_reader, "update", refresh)
    assert game_client.post(API + "/scan").json()["report"]["planets"] == [first, second, third]
    refresh.assert_not_awaited()
    assert not game.actions()


def test_partial_recent_inventory_is_completed_in_one_read(game_client, game, monkeypatch):
    bot = game_client.app.state.bot
    monkeypatch.setattr(bot.supervisor, "_scope", lambda: "univers-test")
    raw = deepcopy(REPORT)
    for planet in raw["planets"]:
        planet["staff"]["pilote"] = None
    fake_report(bot, monkeypatch, raw)
    # Un autre passage avait seulement besoin des mineurs et n'a pas cherché les pilotes absents.
    rows = [{"name": p["name"], "coords": p["coords"], "levels": {}, "units": {"mineur": 10}}
            for p in raw["planets"]]
    rows[0]["units"]["pilote"] = 12
    bot.inventory.set(rows, "passage", scope="univers-test")
    for row, count in zip(rows, (13, 0, 0)):
        row["units"]["pilote"] = count
    read = AsyncMock(return_value=(rows, {}))
    monkeypatch.setattr(bot.engine, "read_inventory", read)
    planets = game_client.post(API + "/scan").json()["report"]["planets"]
    assert [p["staff"]["pilote"] for p in planets] == [13, 0, 0]
    read.assert_awaited_once()
    assert not game.actions()


def test_inventory_must_match_by_name_and_address_and_contain_valid_counts(game_client, monkeypatch):
    bot = game_client.app.state.bot
    monkeypatch.setattr(bot.supervisor, "_scope", lambda: "univers-test")
    monkeypatch.setattr(bot.inventory_reader, "update", AsyncMock(return_value=None))
    raw = deepcopy(REPORT)
    for planet in raw["planets"]:
        planet["staff"] = {"pilote": None, "technicien": None, "soldat": 10}
    fake_report(bot, monkeypatch, raw)
    first, second, third = [
        {"name": p["name"], "coords": p["coords"], "levels": {}, "units": {"pilote": 0, "technicien": 7}}
        for p in raw["planets"]
    ]
    bot.inventory.set([{**first, "coords": "A10 00 01"}, {**second, "name": "Autre"}, third, third],
                      "test", scope="univers-test")
    result = game_client.post(API + "/scan").json()["report"]["planets"]
    assert result == raw["planets"]
    bot.inventory.set([{**first, "units": {"pilote": False, "technicien": -1}},
                       {**second, "units": {"pilote": "0", "technicien": 1.5}},
                       {**third, "units": {"pilote": 2**53, "technicien": 0}}], "test", scope="univers-test")
    result = game_client.post(API + "/scan").json()["report"]["planets"]
    assert result[:2] == raw["planets"][:2]
    assert result[2]["staff"] == {"pilote": None, "technicien": 0, "soldat": 10}


def test_inventory_unusable_after_restart_failure_or_change_of_account(tmp_path):
    rows = [{"name": CONCORDE, "coords": "Z25 95 16", "levels": {}, "units": {"pilote": 0}}]
    store = InventoryStore(str(tmp_path))
    store.set(rows, "test", scope="univers-a")
    assert store.recent_planets("univers-a", 300) == rows
    assert store.recent_planets("univers-b", 300) is None
    assert store.recent_planets("", 300) is None
    assert InventoryStore(str(tmp_path)).recent_planets("univers-a", 300) is None
    store.set_error("lecture interrompue")
    assert store.recent_planets("univers-a", 300) is None
    assert store.get()["planets"] == rows


def test_staff_refresh_ignores_stale_data_when_the_inventory_is_unavailable(game_client, game, monkeypatch):
    bot = game_client.app.state.bot
    monkeypatch.setattr(bot.supervisor, "_scope", lambda: "univers-test")
    raw = deepcopy(REPORT)
    fake_report(bot, monkeypatch, raw)
    read = AsyncMock(side_effect=GameUiError("tableau indisponible"))
    monkeypatch.setattr(bot.engine, "read_inventory", read)
    assert game_client.post(API + "/scan").status_code == 200
    read.assert_not_awaited()
    raw["planets"][0]["staff"]["pilote"] = None
    for when in (time() - 301, time() + 60):
        bot.inventory.set([{"name": CONCORDE, "coords": "Z25 95 16", "units": {"pilote": 30}}],
                          "test", scope="univers-test")
        bot.inventory._data["read_at"] = when
        response = game_client.post(API + "/scan")
        assert response.status_code == 200
        assert response.json()["report"]["planets"][0]["staff"]["pilote"] is None
    assert read.await_count == 2 and not game.actions()


def test_staff_refresh_aborts_without_saving_if_the_account_changes(game_client, game, monkeypatch):
    bot = game_client.app.state.bot
    scope = "univers-a"
    monkeypatch.setattr(bot.supervisor, "_scope", lambda: scope)
    raw = deepcopy(REPORT)
    fake_report(bot, monkeypatch, raw)
    before = game_client.post(API + "/scan").json()
    raw["planets"][0]["staff"]["pilote"] = None

    async def switch_account():
        nonlocal scope
        scope = "univers-b"
        return [{"name": CONCORDE, "coords": "Z25 95 16", "units": {"pilote": 16}}], {}

    monkeypatch.setattr(bot.engine, "read_inventory", switch_account)
    response = game_client.post(API + "/scan")
    assert response.status_code == 409 and "changement de compte" in response.json()["detail"]
    assert not bot.inventory.get()["planets"]
    scope = "univers-a"
    assert game_client.get(API).json() == before and not game.actions()


@pytest.fixture
def yard(game_client, monkeypatch):
    fake_report(game_client.app.state.bot, monkeypatch)
    assert game_client.post(API + "/scan").status_code == 200
    return game_client


def add(client, **extra):
    data = client.get(API).json()
    res = client.put(API, json={"revision": data["revision"], "line": {**LINE, **extra}})
    assert res.status_code == 200, res.text
    return res.json()["queue"][-1]


def launch_body(client) -> dict:
    data = client.get(API).json()
    return {"revision": data["revision"], "ids": [row["id"] for row in data["queue"]]}


def run(client, expected: int = 200) -> str:
    response = client.post(API + "/run", json=launch_body(client))
    assert response.status_code == expected, response.text
    return response.json()["result" if expected == 200 else "detail"]


def test_failed_scan_identifies_the_step_without_leaking_data(yard, game, monkeypatch):
    add(yard)
    before = yard.get(API).json()
    first, *others = REPORT["planets"]
    invalid = {**first, "staff": {"confidentiel": "valeur-privée"}}
    for raw, reason in [
        (None, "Aucun relevé"),
        (TimeoutError("confidentiel"), "Délai"),
        (BrowserError("confidentiel"), "navigateur"),
        ({**REPORT, "planets": [invalid, *others]}, "planets[0].staff, int_type"),
        ({**REPORT, "models": [{**MODEL, "crew": {"confidentiel": 1.5}}]}, "models[0].crew, int_type"),
        ({**REPORT, "models": [{**MODEL, "cost": [10, 0.1, 0]}]}, "models[0].cost[1], int_type"),
    ]:
        with monkeypatch.context() as patch:
            fake_report(yard.app.state.bot, patch, raw)
            response = yard.post(API + "/scan")
            assert response.status_code == 502 and reason in response.json()["detail"]
            assert "confidentiel" not in response.text and "valeur-privée" not in response.text
            assert yard.get(API).json() == before
    assert not game.actions()


def test_fractional_dock_stops_the_pass_without_changing_the_queue(yard, game, monkeypatch):
    add(yard)
    before = yard.get(API).json()
    first, *others = REPORT["planets"]
    invalid = {**first, "dock": {"confidentiel": 1.2}}
    fake_report(yard.app.state.bot, monkeypatch, {**REPORT, "planets": [invalid, *others]})
    result = run(yard, 502)
    assert "planets[0].dock, int_type" in result and "confidentiel" not in result
    assert yard.get(API).json() == before
    assert not game.actions()


def test_only_live_personnel_can_be_fractional():
    first, *others = REPORT["planets"]
    snapshot = {**first, "dock": {"anode": 2.0}, "staff": {"soldat": 4.99}}
    raw = {**REPORT, "planets": [snapshot, *others]}
    report = YardReport.model_validate(raw, context={"scan": True})
    assert report.planets[0].dock == {"anode": 2}
    assert report.planets[0].staff == {"soldat": 4}
    assert YardReport.model_validate_json(report.model_dump_json()) == report
    with pytest.raises(ValidationError):
        YardReport.model_validate(raw)
    for invalid in [True, -0.5, "12", float("inf"), float("nan"), 2**53]:
        snapshot["staff"]["soldat"] = invalid
        with pytest.raises(ValidationError):
            YardReport.model_validate(raw, context={"scan": True})


def test_only_selected_mode_and_planet_are_used(yard, game):
    add(yard, mode="parts")
    add(yard, planet=EGIDE, qty=1)
    result = run(yard)
    assert "3 lancements confirmés" in result
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2), (CONCORDE, "Canon laser", 4)]
    assert _made(game, "ship") == [(EGIDE, "Anode", 1)]
    data = yard.get(API).json()
    assert data["queue"] == []
    row, = data["assemblies"]
    assert (row["planet"], row["model"], row["qty"]) == (CONCORDE, "anode", 2)
    assert not yard.get("/api/features").json()["bot_on"]
    assert any(e["feature"] == "ships" and e["kind"] == "launch" for e in yard.app.state.bot.logs())


def test_partial_direct_production_keeps_only_the_balance(yard, game):
    add(yard, planet=STRATE, qty=20)
    run(yard)
    assert _made(game, "ship") == [(STRATE, "Anode", 17)]
    assert yard.get(API).json()["queue"][0]["remaining"] == {"anode": 3}
    game.set_stocks(2, Fer=7.3e6)
    yard.portal.call(yard.app.state.bot._page.reload)
    run(yard)
    assert _made(game, "ship")[-1] == (STRATE, "Anode", 3)
    assert yard.get(API).json()["queue"] == []
    assert not yard.get(API).json()["assemblies"]


def test_partial_parts_do_not_replay_the_first_component(yard, game):
    game.set_stocks(0, Fer=1293)
    add(yard, mode="parts")
    run(yard)
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2), (CONCORDE, "Canon laser", 1)]
    assert yard.get(API).json()["queue"][0]["remaining"] == {"weapon_laser": 3}
    assert not yard.get(API).json()["assemblies"]
    game.set_stocks(0, Fer=5000)
    yard.portal.call(yard.app.state.bot._page.reload)
    run(yard)
    assert _made(game, "component")[-1:] == [(CONCORDE, "Canon laser", 3)]
    assert len(_made(game, "component")) == 3 and not _made(game, "ship")
    data = yard.get(API).json()
    assert not data["queue"] and data["assemblies"][0]["qty"] == 2


def test_one_click_handles_two_orders_for_the_same_component(yard, game) -> None:
    add(yard, mode="parts", model="autre", qty=3)
    add(yard, mode="parts", model="autre", qty=5)
    run(yard)
    data = yard.get(API).json()
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 3), (CONCORDE, "Chasseur", 5)]
    assert not data["queue"] and not _made(game, "ship")
    row, = data["assemblies"]
    assert (row["planet"], row["model"], row["qty"]) == (CONCORDE, "autre", 8)


def test_pending_launch_is_held_even_if_cooldown_expires(yard, game, monkeypatch):
    game.reset(no_debit=True)
    monkeypatch.setattr(builder, "CONFIRM_SECONDS", 0.1)
    add(yard)
    assert "vérifier" in run(yard, 502)
    assert yard.get(API).json()["queue"][0]["pending"]
    yard.app.state.bot.shipper._cooldown.clear()
    run(yard)
    assert len(_made(game, "ship")) == 1


@pytest.mark.parametrize("case", ["nouvelle", "existante", "autre_quantité", "autre_planète"])
def test_slow_small_component_needs_a_new_matching_job(yard, game, monkeypatch, case):
    game.reset(slow_build=True)
    bot = yard.app.state.bot
    page = bot._page
    monkeypatch.setattr(quantity_pass, "UNVERIFIABLE_WAIT_SECONDS", 0.1)
    job = {"type": "component", "id": "infra_chasseur", "quantity": 2, "planetId": "p1"}

    async def setup():
        await bot.workshop.parts._open_yard()
        await page.route("**/assets/useGameStore-queue.js",
                         lambda route: route.fulfill(content_type="text/javascript", body=MODULE))
        await page.evaluate("""async planet => {
          window.fleetState = {activePlanetId:planet.id, planets:[planet]};
          await import("/assets/useGameStore-queue.js");
        }""", {"id": "p1", "name": CONCORDE, "spatialLocation": {"address": "Z25 95 16"},
               "activeShipyard": [job] if case == "existante" else [], "constructionQueue": None})

    yard.portal.call(setup)
    launch = quantity_pass.click_launch

    async def delayed(*args):
        await launch(*args)
        if case == "autre_quantité":
            job["quantity"] = 1
        if case == "autre_planète":
            job["planetId"] = "p2"
        await page.evaluate("""job => {
          const planet = window.fleetState.planets[0];
          planet.activeShipyard = [job];
          planet.constructionQueue = [job];
        }""", job)

    monkeypatch.setattr(quantity_pass, "click_launch", delayed)
    add(yard, mode="parts", model="autre")
    run(yard, 200 if case == "nouvelle" else 502)
    data = yard.get(API).json()
    queue = data["queue"]
    if case == "nouvelle":
        assert not queue and data["assemblies"][0]["qty"] == 2
    else:
        assert queue[0]["pending"] == "2 × Chasseur" and not data["assemblies"]
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2)]
    assert not _made(game, "ship")


def test_invalid_or_stale_changes_and_foreign_origins_are_rejected(yard, game, monkeypatch):
    data = yard.get(API).json()
    body = {"revision": data["revision"], "line": LINE}
    headers = {"Origin": "https://example.org"}
    assert yard.post(API + "/scan", headers=headers).status_code == 403
    assert yard.put(API, headers=headers, json=body).status_code == 403
    for extra in ({"mode": "assembly"}, {"qty": 0}, {"qty": True}, {"qty": 1.2}, {"parts": {}}, {"repeat": True}):
        assert yard.put(API, json={**body, "line": {**LINE, **extra}}).status_code == 422
    for extra in ({"model": "inconnu"}, {"planet": "inconnue"}, {"mode": "parts", "qty": 10**9}):
        assert yard.put(API, json={**body, "line": {**LINE, **extra}}).status_code == 409
    add(yard)
    assert yard.put(API, json=body).status_code == 409
    bot = yard.app.state.bot
    bot._manual = True
    assert yard.post(API + "/scan").status_code == 409
    assert "contrôle manuel" in run(yard, 409)
    bot._manual = False
    fake_report(bot, monkeypatch, {**REPORT, "models": [{**MODEL, "parts": {"infra_chasseur": 1}}]})
    assert "à vérifier" in run(yard)
    assert yard.get(API).json()["queue"][0]["stale"]
    assert not game.actions()


def test_save_progress_and_separate_accounts(tmp_path):
    store = WorkshopStore(str(tmp_path))
    data = store.read("univers-a")
    data.report = YardReport.model_validate(REPORT)
    data.change(Change(revision=0, line=LINE))
    data.queue[0].remaining = {"anode": 1}
    store.save("univers-a", data)
    assert not store.read("univers-b").queue
    assert WorkshopStore(str(tmp_path)).read("univers-a") == data


def test_launch_is_limited_to_the_visible_saved_orders_and_cannot_be_replayed(yard, game) -> None:
    first = add(yard, qty=1)
    stale = launch_body(yard)
    other = add(yard, planet=EGIDE, qty=3)
    url = API + "/run"
    assert yard.post(url, json=stale).status_code == 409
    body = {**launch_body(yard), "ids": [first["id"]]}
    assert yard.post(url, json=body, headers={"Origin": "https://example.org"}).status_code == 403
    for ids in [["intrus"], [first["id"], first["id"]]]:
        assert yard.post(url, json={**body, "ids": ids}).status_code == 409
    assert not game.actions()
    assert yard.post(url, json=body).json()["queue"] == [other]
    assert yard.post(url, json=body).status_code == 409
    assert _made(game, "ship") == [(CONCORDE, "Anode", 1)]
    run(yard)
    assert _made(game, "ship")[-1] == (EGIDE, "Anode", 3)
    assert not yard.get(API).json()["queue"]


def test_reloading_pending_click_and_rejecting_corrupt_progress(tmp_path):
    store = WorkshopStore(str(tmp_path))
    data = store.read("univers-a")
    data.report = YardReport.model_validate(REPORT)
    data.change(Change(revision=0, line={**LINE, "mode": "parts"}))
    data.queue[0].pending = "1 × Chasseur"
    store.save("univers-a", data)
    loaded = WorkshopStore(str(tmp_path)).read("univers-a")
    assert loaded.queue[0].pending == "1 × Chasseur"
    with pytest.raises(ValueError, match="entamé"):
        loaded.change(Change(revision=loaded.revision, line=LINE, id=loaded.queue[0].id))
    path, = tmp_path.glob("shipbuilding-*.json")
    loaded.queue[0].remaining = {"weapon_laser": 5}
    path.write_text(loaded.model_dump_json(), encoding="utf-8")
    with pytest.raises(OSError, match="conservé"):
        WorkshopStore(str(tmp_path)).read("univers-a")
    assert path.read_text(encoding="utf-8") == loaded.model_dump_json()


def test_old_lists_are_not_executed_when_the_new_queue_is_empty(yard, game):
    for endpoint, item in [("ships", "Anode"), ("components", "chasseur")]:
        line = {"item": item, "mode": "fixed", "amount": 1, "planets": [CONCORDE]}
        yard.put("/api/" + endpoint, json={"queue": [line]}).raise_for_status()
    assert yard.post(API + "/run", json=launch_body(yard)).status_code == 422
    assert not game.actions()


def test_old_timer_and_repeat_are_ignored_and_only_confirmed_sets_are_recovered(tmp_path) -> None:
    settings = {"enabled": True, "min_minutes": 5, "max_minutes": 10, "ignore_planning": True}
    saved = {"features": {"ships": settings}, "order": ["ships", "devices"]}
    (tmp_path / "features.json").write_text(json.dumps(saved))
    features = FeatureStore(str(tmp_path), FEATURES, 1)
    assert "ships" not in features.order and not features.any_ignores_planning()
    assert features.order[0] == "devices"
    store = WorkshopStore(str(tmp_path))
    data = store.read("univers-a")
    data.report = YardReport.model_validate(REPORT)
    data.change(Change(revision=0, line={**LINE, "mode": "parts", "qty": 5}))
    store.save("univers-a", data)
    path, = tmp_path.glob("shipbuilding-*.json")
    old = data.model_dump(exclude={"assemblies"})
    old["queue"][0].update(repeat=True, remaining={"weapon_laser": 4})
    path.write_text(json.dumps(old))
    new = WorkshopStore(str(tmp_path))
    data = new.read("univers-a")
    assert "repeat" not in data.queue[0].model_dump()
    row, = data.assemblies
    assert row.qty == 3
    data.change(AssemblyChange(revision=data.revision, id=row.id, qty=None))
    new.save("univers-a", data)
    again = WorkshopStore(str(tmp_path)).read("univers-a")
    assert not again.assemblies
    again.confirm(again.queue[0], "weapon_laser", 4)
    assert not again.queue and again.assemblies[0].qty == 2


def test_count_complete_sets_incrementally_even_after_manual_adjustments_and_restart(tmp_path) -> None:
    store = WorkshopStore(str(tmp_path))
    data = store.read("univers-a")
    data.report = YardReport.model_validate(REPORT)
    for planet in (CONCORDE, EGIDE, CONCORDE):
        data.change(Change(revision=0, line={**LINE, "planet": planet, "mode": "parts", "qty": 5}))
    first, second, third = data.queue
    data.confirm(first, "weapon_laser", 7)
    assert not data.assemblies
    data.confirm(first, "infra_chasseur", 4)
    row, = data.assemblies
    assert row.qty == 3
    data.change(AssemblyChange(revision=0, id=row.id, qty=1))
    data.confirm(first, "infra_chasseur", 1)
    assert row.qty == 1
    data.confirm(first, "weapon_laser", 3)
    assert row.qty == 3
    for order in (second, third):
        data.confirm(order, "infra_chasseur", 5)
        data.confirm(order, "weapon_laser", 10)
    assert not data.queue
    assert [(r.planet, r.qty) for r in data.assemblies] == [(CONCORDE, 8), (EGIDE, 5)]
    store.save("univers-a", data)
    assert not store.read("univers-b").assemblies
    assert WorkshopStore(str(tmp_path)).read("univers-a") == data


def test_edit_and_remove_only_the_tracked_quantity(yard, game) -> None:
    add(yard, mode="parts", model="autre")
    run(yard)
    queued = add(yard, planet=EGIDE)
    before = yard.get(API).json()
    row, = before["assemblies"]
    url = API + "/assembly"
    body = {"revision": before["revision"], "id": row["id"], "qty": 1}
    assert yard.put(url, json=body, headers={"Origin": "https://example.org"}).status_code == 403
    assert yard.put(url, json={**body, "id": queued["id"]}).status_code == 409
    for qty in (0, -1, 1.5, True, 10**9 + 1):
        assert yard.put(url, json={**body, "qty": qty}).status_code == 422
    assert yard.put(url, json={"revision": before["revision"], "id": row["id"]}).status_code == 422
    changed = yard.put(url, json=body).json()
    assert changed["assemblies"] == [{**row, "qty": 1}]
    assert yard.put(url, json={**body, "qty": None}).status_code == 409
    removed = yard.put(url, json={**body, "revision": changed["revision"], "qty": None}).json()
    assert not removed["assemblies"] and removed["queue"] == [queued]
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2)] and not _made(game, "ship")


def test_manual_control_keeps_the_queue_intact_and_prevents_any_click(yard, game, monkeypatch) -> None:
    add(yard, mode="parts")
    before = yard.get(API).json()
    monkeypatch.setattr(yard.app.state.bot.target(), "_manual", True)
    assert "contrôle manuel" in run(yard, 409)
    assert yard.get(API).json() == before and not game.actions()


def test_busy_and_read_only_bot_refuse_the_click_without_scheduling_a_retry(yard, game) -> None:
    add(yard)
    bot = yard.app.state.bot
    yard.portal.call(bot.work.acquire)
    try:
        assert "en cours" in run(yard, 409)
    finally:
        yard.portal.call(bot.work.release)
    yard.put("/api/preferences", json={"engine": "api"}).raise_for_status()
    assert "moteur" in run(yard, 409)
    assert not bot.workshop.running and not game.actions()


def test_second_tab_cannot_edit_or_launch_during_a_click(yard, game, monkeypatch) -> None:
    workshop = yard.app.state.bot.workshop
    order = add(yard, mode="parts", model="autre")
    body = launch_body(yard)
    started, resume = threading.Event(), asyncio.Event()
    read = workshop._read_report

    async def hold_scan() -> YardReport:
        started.set()
        await asyncio.wait_for(resume.wait(), timeout=10)
        return await read()

    monkeypatch.setattr(workshop, "_read_report", hold_scan)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(yard.post, API + "/run", json=body)
        try:
            assert started.wait(timeout=5) and yard.get(API).json()["running"]
            assert yard.post(API + "/run", json=body).status_code == 409
            assert yard.post(API + "/scan").status_code == 409
            change = {"revision": body["revision"], "id": order["id"]}
            assert yard.put(API, json=change).status_code == 409
            assert yard.put(API, json={"revision": body["revision"], "line": LINE}).status_code == 409
        finally:
            yard.portal.call(resume.set)
        first.result().raise_for_status()
    assert not workshop.running
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2)]
    assert not _made(game, "ship")
    assert yard.get(API).json()["assemblies"][0]["qty"] == 2


def test_changed_recipe_never_merges_with_a_previous_assembly(yard, game, monkeypatch) -> None:
    workshop = yard.app.state.bot.workshop
    add(yard, mode="parts")
    scope = workshop.scope()
    data = workshop.store.read(scope)
    first, = data.queue
    data.confirm(first, "infra_chasseur", 2)
    data.confirm(first, "weapon_laser", 4)
    workshop.store.save(scope, data)
    new_model = {**MODEL, "parts": {"infra_chasseur": 1}}
    fake_report(yard.app.state.bot, monkeypatch, {**REPORT, "models": [new_model]})
    yard.post(API + "/scan").raise_for_status()
    add(yard, mode="parts", qty=3)
    run(yard)
    before, after = yard.get(API).json()["assemblies"]
    assert before["stale"] and before["qty"] == 2
    assert not after["stale"] and after["qty"] == 3
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 3)]

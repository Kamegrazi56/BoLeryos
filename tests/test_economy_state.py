"""Relevés de production et décisions sans navigation, sur le faux jeu."""

import asyncio
import time
from unittest.mock import AsyncMock

import httpx
import pytest

from app.api_engine import ApiEngine, BUILDING_IDS, UNIT_IDS
from app.components import COMPONENT_LABELS
from app.constructions import BUILDINGS
from app.devices import DEVICE_LABELS
from app.economy_state import DEVICE_IDS, PART_IDS, TECH_IDS, production, queue_ends, research_levels
from app.engine import HybridEngine, economic_read
from app.optimisation_pass import _fresh_plan
from app.planets import GameUiError, Interrupted, READ_PLANETS_JS, parse_planets
from app.populations import POPULATIONS
from app.researches import RESEARCH_IDS
from tests.test_optimisation_pilot import settings


HOME = "8-50-Concorde"
OTHER = "6-79-Egide"


def _state() -> dict:
    planets = []
    for i, (name, address) in enumerate([(HOME, "Z25 95 16"), (OTHER, "M69 38 06")]):
        planets.append({
            "id": f"p{i}", "name": name, "spatialLocation": {"address": address},
            "resources": {"fer": 10 + i, "cristal": 10, "ether": 1.5},
            "buildings": {"mineFer": 14 + i}, "groundUnits": dict.fromkeys(UNIT_IDS, 100 + i),
            "ships": {"v": 42 + i}, "shipModels": [{"name": "Anode", "id": "v", "role": "military"}],
            "components": {"weapon_laser": 7 + i}, "specialUnits": {"sp_probe": 9 + i},
            "constructionQueue": [], "activeConstruction": None, "activeResearch": None, "activeShipyard": None,
        })
    return {"planets": planets, "activePlanetId": "p1", "techs": dict.fromkeys(TECH_IDS, 11)}


def _setup(client, monkeypatch, state):
    client.put("/api/preferences", json={"engine": "hybrid"}).raise_for_status()
    bot = client.app.state.bot
    reader = AsyncMock(return_value=state)
    monkeypatch.setattr(bot.api_engine, "state", reader)
    return bot, reader


def test_catalogues_match_the_six_features():
    assert set(BUILDING_IDS.values()) == {b.id for b in BUILDINGS}
    assert set(UNIT_IDS.values()) == {p.id for p in POPULATIONS}
    assert set(TECH_IDS.values()) == RESEARCH_IDS
    assert set(DEVICE_IDS.values()) == set(DEVICE_LABELS)
    assert set(PART_IDS.values()) == set(COMPONENT_LABELS)
    assert research_levels({"techs": {"ions": 4, "laser": False, "armes": -3, "coque": 1.1}}) == {"technologie-ionique": 4}
    assert production(_state(), "ships", []).counts == {HOME: {"Anode": 42}, OTHER: {"Anode": 43}}


@pytest.mark.parametrize("cause", ["address", "name", "count", "catalog", "queue", "model", "foreign", "duplicate"])
def test_partial_or_ambiguous_production_is_rejected(cause):
    state = _state()
    first, second = state["planets"]
    known = []
    if cause == "address":
        second["spatialLocation"] = first["spatialLocation"]
    elif cause == "name":
        second["name"] = HOME.lower()
    elif cause == "count":
        first["ships"]["v"] = True
    elif cause == "catalog":
        del first["ships"]
    elif cause == "queue":
        first["constructionQueue"] = [{"planetId": second["id"]}]
    elif cause == "model":
        second["shipModels"][0]["id"] = "v2"
    elif cause == "duplicate":
        known = [{"name": HOME}, {"name": HOME}]
    else:
        known = [{"name": HOME, "coords": "A00 00 01"}, {"name": OTHER}]
    with pytest.raises(GameUiError):
        production(state, "ships", known)


def test_group_is_one_read_and_never_reused_across_passes(game_client, monkeypatch):
    state = _state()
    bot, read = _setup(game_client, monkeypatch, state)
    browser = AsyncMock(side_effect=AssertionError("aucune visite de l'inventaire"))
    monkeypatch.setattr(bot.inventory_reader, "read", browser)

    async def run():
        with economic_read(bot.engine):
            scan = await bot.supervisor.scan_locked("optimisation")
            rows = await bot.inventory_reader.update("optimisation")
        return scan["planets"][0]["fer"], rows[0]["stocks"]["fer"]

    assert game_client.portal.call(run) == (10, 10)
    read.assert_awaited_once_with(fresh=True)
    state["planets"][0]["resources"]["fer"] = 20
    assert game_client.portal.call(run) == (20, 20)
    assert read.await_count == 2
    browser.assert_not_awaited()


@pytest.mark.parametrize("missing", [True, False], ids=["absente", "nulle"])
def test_active_jobs_without_general_queue_survive_a_direct_optimisation_read(missing):
    state = _state()
    planet = state["planets"][0]
    if missing:
        del planet["constructionQueue"]
    else:
        planet["constructionQueue"] = None
    end = int((time.time() + 120) * 1000)
    planet["activeConstruction"] = [{"id": "mineFer", "finishTime": end}]
    planet["activeResearch"] = [{"id": "laser", "finishTime": end + 1000}]
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json={"state": state})

    class Session:
        api_session = {"base": "https://kael-api.aleryos.com", "headers": {"authorization": "test"}}

    browser, notes = AsyncMock(), []
    engine = HybridEngine(browser, ApiEngine(Session(), httpx.MockTransport(handler)), notes.append)

    async def read():
        with economic_read(engine):
            await engine.scan_planets()
            return await engine.read_inventory()

    rows, _ = asyncio.run(read())
    assert rows[0].get("queue_ends") == {"building": end / 1000, "tech": (end + 1000) / 1000}
    assert calls == [("POST", "/join")] and not notes
    browser.read_inventory.assert_not_awaited()


def test_null_queues_never_hide_adjacent_jobs_or_add_them_to_stock():
    state = _state()
    home, other = state["planets"]
    home["constructionQueue"] = None
    home["activeShipyard"] = [{"id": key, "quantity": 3} for key in ("v", "weapon_laser", "sp_probe")]
    end = int((time.time() + 300) * 1000)
    other["constructionQueue"] = [{"type": "unit", "id": "mineur", "finishTime": end}]
    assert queue_ends(home) == {}
    assert queue_ends(other) == {"unit": end / 1000}
    for kind, label, owned in [("ships", "Anode", 42), ("components", "canon-laser", 7),
                               ("devices", "sonde-spatiale", 9)]:
        data = production(state, kind, [])
        assert data.queued == {(HOME, label)}
        assert (data.counts[HOME][label], data.counts[OTHER][label]) == (owned, owned + 1)


@pytest.mark.parametrize("field,value,kind", [
    ("constructionQueue", {"secret": "privé"}, "objet"), ("activeConstruction", False, "booléen"),
    ("activeResearch", 0, "nombre"), ("activeShipyard", "", "texte"), ("activeShipyard", {}, "objet"),
    ("activeResearch", ["privé"], "texte"), ("constructionQueue", [None], "null"),
    ("constructionQueue", [{"id": "privé"}], "type de travail"), ("activeShipyard", [{}], "article"),
    ("constructionQueue", [{"type": "ship", "id": {"secret": "privé"}}], "article"),
    ("activeShipyard", [{"id": "v", "planetId": "privé"}], "planète différente"),
])
def test_ambiguous_queue_falls_back_without_logging_contents(field, value, kind):
    state = _state()
    state["planets"][1][field] = value
    api = ApiEngine(None)
    api.state = AsyncMock(return_value=state)
    browser, notes = AsyncMock(), []
    browser.read_inventory.return_value = ([], {})
    engine = HybridEngine(browser, api, notes.append)

    async def read():
        with economic_read(engine):
            await engine.scan_planets()
            assert await engine.read_inventory() == ([], {})
        assert await engine.read_production("ships", []) is None

    asyncio.run(read())
    browser.scan_planets.assert_awaited_once()
    browser.read_inventory.assert_awaited_once()
    assert len(notes) == 2
    assert all(field in note and kind in note and "navigateur" in note for note in notes)
    assert all("secret" not in note and "privé" not in note and OTHER not in note for note in notes)


def test_active_jobs_and_queued_copies_are_counted_once():
    state = _state()
    p = state["planets"][0]
    end = int((time.time() + 120) * 1000)
    p["activeConstruction"] = [{"id": "mineFer", "finishTime": end}]
    p["activeResearch"] = [{"id": "laser", "finishTime": end}]
    p["activeShipyard"] = [{"id": "v", "quantity": 3, "finishTime": end}]
    p["constructionQueue"] = [{"id": "v", "type": "ship", "quantity": 3, "finishTime": end}]
    assert queue_ends(p) == {"building": end / 1000, "tech": end / 1000}
    ships = production(state, "ships", [])
    assert ships.counts[HOME]["Anode"] == 42 and ships.queued == {(HOME, "Anode")}


def test_model_scan_also_checks_other_shipyards_without_another_request(game_client, game, monkeypatch):
    state = _state()
    home, other = state["planets"]
    home["activeShipyard"] = [{"id": "v", "quantity": 3}]
    del other["activeShipyard"]
    bot, read = _setup(game_client, monkeypatch, state)
    game_client.post("/api/planets/scan").raise_for_status()
    read.reset_mock()
    page = bot._page.url
    result = game_client.post("/api/models/scan").json()
    read.assert_awaited_once_with(fresh=True)
    assert not result["error"] and result["models"][0]["owned"] == 43
    message, = [e["msg"] for e in bot.logs() if "Assemblages · lecture directe" in e["msg"]]
    assert "2 planète" in message and "activeConstruction" in message and "activeResearch" in message
    assert "activeShipyard" not in message and "constructionQueue" not in message
    assert HOME not in message and "Anode" not in message

    # Une file illisible sur la planète inactive empêche de valider ses stocks, pas de lire le catalogue.
    home["activeShipyard"] = {"privé": "confidentiel"}
    read.reset_mock()
    second = game_client.post("/api/models/scan").json()
    read.assert_awaited_once_with(fresh=True)
    assert not second["error"] and second["models"] == result["models"]
    warning, = [e["msg"] for e in bot.logs() if "Assemblages · modèles lus" in e["msg"]]
    assert "activeShipyard" in warning and "objet" in warning
    assert "privé" not in warning and "confidentiel" not in warning and HOME not in warning
    assert bot._page.url == page and not game.actions()


def test_no_page_opened_when_all_six_targets_are_reached(game_client, game, monkeypatch):
    state = _state()
    # Une troupe étrangère à la liste est absente, sans raison d'ouvrir l'inventaire.
    del state["planets"][0]["groundUnits"]["pilote"]
    bot, reader = _setup(game_client, monkeypatch, state)
    page = bot._page.url
    assert len(game_client.post("/api/planets/scan").json()["planets"]) == 2
    ships = game_client.post("/api/models/scan").json()["models"]
    assert [(s["name"], s["owned"], s["planet"]) for s in ships] == [("Anode", 43, OTHER)]
    for kind, key, stock in [("devices", "sonde-spatiale", 9), ("components", "canon-laser", 7)]:
        inv = game_client.post(f"/api/{kind}/inventory/refresh").json()["inventory"]
        assert not inv["error"] and inv["counts"][HOME][key] == stock and inv["counts"][OTHER][key] == stock + 1
    reader.reset_mock()
    guard = AsyncMock(side_effect=AssertionError("visite inutile"))
    for runner, method in [(bot.inventory_reader, "read"), (bot.builder, "_planet"), (bot.researcher, "_attempt"), (bot.recruiter, "_open_staff"),
                           (bot.shipper, "_open_yard"), (bot.device_producer, "_read_away"), (bot.producer, "_open_yard")]:
        monkeypatch.setattr(runner, method, guard)
    settings = [
        ("constructions", bot.builder, {"planets": [], "queue": [{"building": "mine-de-fer", "level": 14}]}),
        ("researches", bot.researcher, {"planet": OTHER, "queue": [{"research": "ordinateur-quantique", "level": 11}]}),
        ("populations", bot.recruiter, {"queue": [{"population": "mineur", "mode": "target", "amount": 90, "planets": []}]}),
    ]
    for route, runner, item in (("ships", bot.shipper, "Anode"), ("devices", bot.device_producer, "sonde-spatiale"),
                                ("components", bot.producer, "canon-laser")):
        settings.append((route, runner, {"queue": [{"item": item, "mode": "target", "amount": 7, "planets": [], "repeat": True}]}))
    for route, runner, config in settings:
        game_client.put(f"/api/{route}", json=config).raise_for_status()
        game_client.portal.call(runner.run_pass)
    assert reader.await_count == 6 and bot._page.url == page and not game.actions()
    guard.assert_not_awaited()
    assert not bot.researches.get()["queue"]


@pytest.mark.parametrize("separate", [False, True], ids=["file-commune", "travaux-actifs"])
def test_queues_keep_stock_separate_and_prevent_a_second_order(game_client, game, monkeypatch, separate):
    state = _state()
    end = int((time.time() + 300) * 1000)
    home = state["planets"][0]
    home["constructionQueue"] = [
        {"type": kind, "id": item, "finishTime": end, "planetId": "p0"}
        for kind, item in (("building", "mineFer"), ("tech", "laser"), ("unit", "mineur"),
                           ("component", "weapon_laser"), ("ship", "v"), ("special", "sp_probe"))
    ]
    if separate:
        home["activeShipyard"] = [{"id": job["id"]} for job in home["constructionQueue"][3:]]
        home["constructionQueue"] = home["constructionQueue"][:3]
    bot, read = _setup(game_client, monkeypatch, state)
    game_client.post("/api/planets/scan").raise_for_status()
    game_client.post("/api/models/scan").raise_for_status()
    inventory = game_client.post("/api/constructions/inventory/refresh").json()["inventory"]
    assert inventory["planets"][0]["queue_ends"] == dict.fromkeys(["building", "unit", "tech"], end / 1000)
    page = bot._page.url
    for runner, key in [(bot.device_producer, "sonde-spatiale"), (bot.shipper, "Anode"), (bot.producer, "canon-laser")]:
        assert production(state, runner.feature_id, []).queued == {(HOME, key)}
        line = {"item": key, "mode": "target", "amount": 50, "planets": [HOME], "repeat": False}
        game_client.put(f"/api/{runner.feature_id}", json={"queue": [line]}).raise_for_status()
        read.reset_mock()
        game_client.portal.call(runner.run_pass)
        read.assert_awaited_once_with(fresh=True)
        assert runner.store.get()["queue"] and bot._page.url == page and not game.actions()
    assert bot.component_counts.get()["counts"][HOME]["canon-laser"] == 7
    assert bot.device_counts.get()["counts"][HOME]["sonde-spatiale"] == 9


def test_optimisation_uses_one_snapshot_for_all_three_queues(game_client, game, monkeypatch):
    state = _state()
    end = int((time.time() + 300) * 1000)
    state["planets"][0]["constructionQueue"] = [
        {"type": kind, "id": item, "finishTime": end, "planetId": "p0"}
        for kind, item in (("unit", "mineur"), ("building", "mineFer"), ("tech", "laser"))
    ]
    bot, read = _setup(game_client, monkeypatch, state)
    settings(game_client)
    bot.scheduler._on = True
    plan = game_client.portal.call(_fresh_plan, bot, "populations")
    read.assert_awaited_once_with(fresh=True)
    assert plan["research"]["status"] == "En recherche"
    assert plan["planets"][0]["building"]["status"] == "Construction en cours"
    assert plan["planets"][0]["army"]["status"] == "Formation en cours"
    assert plan["planets"][1]["army"]["status"] != "Formation en cours"
    assert not game.actions()


def test_component_survey_after_423_uses_only_the_game_cards(game_client, game, monkeypatch):
    game_client.post("/api/planets/scan").raise_for_status()
    bot, read = _setup(game_client, monkeypatch, _state())
    read.side_effect = GameUiError("l'API du jeu a répondu 423")
    game.set_prod(1, "Canon laser", owned=37)
    inv = game_client.post("/api/components/inventory/refresh").json()["inventory"]
    read.assert_awaited_once_with(fresh=True)
    assert not inv["error"] and inv["counts"][OTHER]["canon-laser"] == 37
    assert any("423" in event["msg"] and "navigateur" in event["msg"] for event in bot.logs())
    assert not game.actions()


def test_the_card_can_cancel_a_missing_quantity_before_an_order(game_client, game, monkeypatch):
    bot, read = _setup(game_client, monkeypatch, _state())
    game_client.post("/api/planets/scan").raise_for_status()
    line = {"item": "canon-laser", "mode": "target", "amount": 12, "planets": [HOME], "repeat": False}
    game_client.put("/api/components", json={"queue": [line]}).raise_for_status()
    # Le relevé annonce 7. Le contrôle final sur la carte en trouve 100.
    final = AsyncMock(wraps=bot.producer._read_pop_cards)
    monkeypatch.setattr(bot.producer, "_read_pop_cards", final)
    read.reset_mock()
    game_client.portal.call(bot.producer.run_pass)
    read.assert_awaited_once_with(fresh=True)
    final.assert_awaited()
    assert not game.actions()


def test_direct_session_cannot_cross_universes_or_survive_logout():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"state": _state()})

    class Page:
        url = "https://aleryos.com/game/kael/empire"

        def is_closed(self):
            return False

    class Session:
        _page = Page()
        api_session = {"base": "https://kael-api.aleryos.com", "headers": {"authorization": "test"}}

    bot = Session()
    engine = ApiEngine(bot, httpx.MockTransport(handler))
    asyncio.run(engine.scan_economy())
    bot._page.url = "https://aleryos.com/game/asterion/empire"
    with pytest.raises(GameUiError):
        asyncio.run(engine.state())
    bot.api_session = None
    with pytest.raises(GameUiError):
        asyncio.run(engine.state())
    assert calls == ["/join"]


@pytest.mark.parametrize("status", [200, 423])
def test_session_change_while_reading_stops_even_the_fallback(status):
    class Session:
        api_session = {"base": "https://kael-api.aleryos.com", "headers": {"authorization": "first"}}

    bot, browser, notes = Session(), AsyncMock(), []

    def handler(request):
        bot.api_session = {"base": "https://kael-api.aleryos.com", "headers": {"authorization": "second"}}
        return httpx.Response(status, json={"state": _state()})

    engine = HybridEngine(browser, ApiEngine(bot, httpx.MockTransport(handler)), notes.append)
    with pytest.raises(Interrupted, match="session modifiée"):
        asyncio.run(engine.scan_planets())
    browser.scan_planets.assert_not_awaited()
    assert not notes


def test_planet_fallback_ignores_excavations_and_other_targets(game_client):
    page = game_client.app.state.bot._page
    game_client.portal.call(page.set_content, """
        <main><div><span>Cible</span><span>A11 22 33</span><i>8</i><i>9</i><i>0</i></div></main>
        <div data-testid="planet-utility-scroll">
          <button aria-label="Nord M69 38 06"></button>
          <span aria-label="FER : 1 000"></span><span aria-label="CRISTAL : 7"></span><span aria-label="ÉTHER : 0"></span>
        </div>""")
    assert game_client.portal.call(page.evaluate, READ_PLANETS_JS) == [
        {"name": "Nord", "coords": "M69 38 06", "stocks": ["1 000", "7", "0"]}]


def test_closed_planet_menu_needs_no_click_and_ambiguous_names_are_refused(game_client, monkeypatch):
    reader = game_client.app.state.bot.supervisor._reader
    guarded = AsyncMock(side_effect=AssertionError("le menu complet est déjà disponible"))
    monkeypatch.setattr(reader, "_open_window", guarded)
    planets = game_client.post("/api/planets/scan").json()["planets"]
    assert len(planets) == 3 and planets[0]["fer"] == 58_000_000
    guarded.assert_not_awaited()
    with pytest.raises(GameUiError):
        parse_planets([{"name": "Nord", "coords": "A00 00 01"}, {"name": "nord", "coords": "B00 00 01"}])


def test_older_menu_with_no_accessible_stock_labels_still_works(game_client):
    page = game_client.app.state.bot._page
    game_client.portal.call(page.set_content, """
        <main><div><span>Cible</span><span>A11 22 33</span><i>8</i><i>9</i><i>0</i></div></main>
        <div><button>Fermer</button><div><span>Nord</span><span>M69 38 06</span>
          <span>1 000</span><span>7</span><span>0</span></div></div>""")
    assert not game_client.portal.call(page.evaluate, READ_PLANETS_JS, True)
    assert game_client.portal.call(page.evaluate, READ_PLANETS_JS) == [
        {"name": "Nord", "coords": "M69 38 06", "stocks": ["1 000", "7", "0"]}]

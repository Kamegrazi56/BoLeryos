"""Conseils économiques sur les seuls relevés d'une instance."""

import time

import pytest

from app.api_engine import inventory_planets
from app.inventory import parse_inventory
from app.optimisation import Activity, advise, army, building
from app.optimisation_rules import (
    BUILD_COST,
    CRYSTAL,
    ENERGY,
    IRON,
    LAB,
    MATRIX,
    RESOURCES,
    SCIENCE_COST,
    SOLAR,
    Planet,
    price,
)
from app.planets import GameUiError

TECH = dict.fromkeys(SCIENCE_COST, 12) | {
    ENERGY: 15, "technologie-laser": 12, "technologie-plasma": 10, "forage-orbital": 7,
    "technologie-exploration": 11, "alliages-de-coque": 10, "technologie-des-boucliers": 10,
}


def colony(name="Nord", iron=29):
    buildings = dict.fromkeys(BUILD_COST, 12) | {
        SOLAR: 32, "centrale-a-impulsion": 0, IRON: iron, CRYSTAL: 28,
        "synthetiseur-d-ether": 26, LAB: 14, MATRIX: 3,
    }
    return Planet(name, buildings, {"mineur": 1100, "scientifique": 50, "ingenieur": 42, "rempart-de-fer": 7},
                  dict.fromkeys(RESOURCES, 40_000_000))


def record(bot, *planets):
    bot.supervisor.scanned_planets = [{"name": p.name, "stock_source": "api", **p.stock} for p in planets]
    bot.supervisor.scan_at = time.time()
    bot.inventory.set([{"name": p.name, "levels": p.buildings, "units": p.units}
                       for p in reversed(planets)], "manuel", TECH)


def test_cost_read_wins_only_at_the_correct_level():
    p = colony()
    p.cards[IRON] = {"level": 29, "costs": {"fer": 6_807_000, "cristal": 1_702_000}}
    choice = building(p, TECH, False)
    assert choice.measured and choice.target == 30
    assert choice.cost == p.cards[IRON]["costs"]
    p.cards[IRON]["level"] = 28
    assert not building(p, TECH, False).measured
    assert price("forage-orbital", 7) == {"fer": 1_177_600, "cristal": 588_800, "ether": 588_800}


def test_power_storage_and_infrastructure_change_the_same_plan():
    p = colony()
    assert building(p, TECH, False).key == IRON
    p.buildings[SOLAR] = 17
    assert building(p, TECH, False).key == SOLAR
    p.buildings[SOLAR] = 32
    p.buildings["hangar-de-fer"] = 3
    assert building(p, TECH, False).key == "hangar-de-fer"
    p = colony(iron=26)
    p.buildings[MATRIX] = 0
    p.buildings[LAB] = 9
    assert building(p, TECH, False).key == LAB
    p.buildings[LAB] = 10
    assert building(p, TECH, False).key == MATRIX


def test_a_local_payment_can_prevent_a_storage_upgrade():
    p = colony()
    p.buildings["cuve-d-ether"] = 3
    p.stock = {"fer": 0, "cristal": 0, "ether": 239_998}
    assert building(p, TECH, False).key == "cuve-d-ether"
    p.stock["ether"] = 50_000
    # Le palier de fer demanderait plus de sept jours de production locale.
    assert building(p, TECH, False).key == CRYSTAL


def test_funding_pressure_changes_the_choice_without_changing_levels():
    p = colony(iron=28)
    p.objectives = [IRON, CRYSTAL]
    p.stock["fer"] = 10_000
    assert building(p, TECH, False).key == IRON
    p.stock.update(fer=40_000_000, cristal=10_000)
    assert building(p, TECH, False).key == CRYSTAL


def test_mismatched_inventory_cannot_supply_a_research_or_foreign_planet(client):
    bot = client.app.state.bot
    record(bot, colony("A"))
    bot.inventory.set([{"name": "B", "levels": colony().buildings, "units": {}}], "manuel", TECH)
    data = client.get("/api/optimisation").json()
    assert data["research"]["id"] is None
    assert [row["name"] for row in data["planets"]] == ["A"]
    assert data["planets"][0]["building"]["id"] is None
    assert data["warnings"]


def test_one_science_for_all_changes_with_limits_and_resources():
    a, b = colony("A", 30), colony("B", 30)
    a.stock["fer"] = 0
    assert advise([a, b], TECH, Activity(quota_full=True))["research"]["id"] == "technologie-exploration"
    result = advise([a, b], TECH, Activity(minings=3, mining_limit=3, quota_full=True))
    assert result["research"]["id"] == "forage-orbital"
    assert result["research"]["planet"] == "B"
    assert "limite" in result["research"]["reason"]
    assert advise([a, b], TECH, Activity(slots_full=True))["research"]["id"] == "ordinateur-quantique"
    assert advise([a, b], TECH, Activity(science_end=time.time() + 50))["research"]["id"] is None
    assert advise([a, b], TECH | {"technologie-plasma": 9}, Activity(minings=3))["research"]["id"] != "forage-orbital"


def test_no_double_spending_and_only_affordable_troops():
    p = colony(iron=30)
    p.building_end = time.time() + 10
    p.stock = price("forage-orbital", 7)
    p.stock["fer"] += 600
    p.stock["cristal"] += 1000
    result = advise([p], TECH, Activity(minings=3))
    row = result["planets"][0]
    assert row["building"]["status"] == "Construction en cours"
    assert result["research"]["id"] == "forage-orbital"
    assert (row["army"]["id"], row["army"]["target"]) == ("mineur", 3927)
    assert result["research"]["lacks"] == {"fer": 1_177_500, "cristal": 391_700}
    p.stock["fer"] = 299
    assert advise([p], TECH, Activity(minings=3))["planets"][0]["army"]["status"] == "Épargner"


def test_administration_depends_on_lab_workload_and_caps():
    p = colony()
    work = building(p, TECH, False)
    assert army(p, TECH, p.stock, False, work)["id"] == "mineur"
    assert army(p, TECH, p.stock, True, work)["id"] == "scientifique"
    p.cards[work.key] = {"duration_s": 86_400}
    assert army(p, TECH, p.stock, False, work)["id"] == "ingenieur"
    p.units["ingenieur"] = 499_999
    assert army(p, TECH, p.stock, False, work)["id"] == "mineur"
    p.units["mineur"] = 1_000_000
    assert army(p, TECH, p.stock, False, work)["target"] == 1
    p.training = True
    assert army(p, TECH, p.stock, False, work)["id"] is None


def test_api_is_scoped_read_only_and_preserves_partial_data(client):
    bot = client.app.state.bot
    url = "/api/optimisation"
    assert client.get(url).json()["planets"] == []
    assert client.post(url).status_code == 405
    first, second = colony("A"), colony("B")
    record(bot, first, second)
    bot.inventory.set([{"name": "B", "levels": second.buildings, "units": second.units}], "manuel")
    bot.supervisor.scan_at -= 7200
    bot.inventory.set_error("détail confidentiel")
    inventories = [bot.inventory, bot.populations, bot.constructions, bot.researches, bot.roi]
    before = [store.get() for store in inventories]
    result = client.get(url)
    assert result.status_code == 200 and "no-store" in result.headers["cache-control"]
    assert "confidentiel" not in result.text
    data = result.json()
    assert data["warnings"] and data["research"]["id"] is None
    assert [row["name"] for row in data["planets"]] == ["A", "B"]
    assert data["planets"][0]["building"]["id"] is None
    assert data["planets"][1]["building"]["id"]
    assert before == [store.get() for store in inventories]


def test_expedition_shortfall_and_returns(client):
    bot = client.app.state.bot
    p = colony()
    record(bot, p)
    bot.explorations.replace({"method": "PILLARS", "composition": "manual", "copies": 2,
                              "units": {"Rempart de Fer": 10}}, [p.name])
    bot.scheduler.store.update("explorations", {"enabled": True, "min_minutes": 5, "max_minutes": 8})
    def recommendation():
        return client.get("/api/optimisation").json()["planets"][0]["army"]

    assert (recommendation()["id"], recommendation()["target"]) == ("rempart-de-fer", 13)
    bot.explorer._returns = [time.time() + 1200]
    assert recommendation()["status"] == "Retour attendu"
    bot.explorer._returns = []
    bot.recruiter._cooldown[(p.name, "rempart-de-fer")] = time.monotonic() + 30
    assert recommendation()["status"] == "Formation en cours"


def test_pending_work_and_existing_supply_booking(client):
    bot = client.app.state.bot
    p = colony()
    record(bot, p)
    bot.roi.set({p.name: {IRON: {"level": 29, "pending": 1, "costs": {"fer": 900, "cristal": 200}}}})
    url = "/api/optimisation"
    assert client.get(url).json()["planets"][0]["building"]["status"] == "Construction en cours"
    bot.roi.set({})
    bot.transporter.bookings[p.name] = ("caserne", 13)
    row = client.get(url).json()["planets"][0]
    assert row["building"]["id"] == "caserne" and row["building"]["target"] == 13
    bot.supervisor.scan_at -= 7200
    assert client.get(url).json()["planets"][0]["building"]["status"] == "À confirmer"


def test_target_is_local_and_no_recruitment_if_prerequisites_are_missing(client):
    bot = client.app.state.bot
    a, b = colony("Nord"), colony("Sud")
    record(bot, a, b)
    bot.populations.replace({"queue": [
        {"population": "rempart-de-fer", "planets": [], "mode": "target", "amount": 100},
        {"population": "rempart-de-fer", "planets": ["Nord"], "mode": "target", "amount": 15},
    ]})
    rows = client.get("/api/optimisation").json()["planets"]
    assert [row["army"]["target"] for row in rows] == [8, 93]
    b.buildings["caserne"] = 9
    record(bot, a, b)
    row = client.get("/api/optimisation").json()["planets"][1]
    assert row["army"]["status"] == "Prérequis" and row["building"]["id"] == "caserne"


def test_automatic_pillar_composition_only_uses_recent_matching_units(client):
    bot = client.app.state.bot
    p = colony()
    record(bot, p)
    bot.scheduler.store.update("explorations", {"enabled": True, "min_minutes": 5, "max_minutes": 8})
    bot.explorations.replace({"method": "PILLARS", "composition": "auto", "copies": 3,
                              "auto_units": ["Rempart de Fer", "Grand Transporteur"]}, [p.name])
    bot.explorer.units_memory.record_sent(p.name, {"Rempart de Fer": 10}, 200, 200, 1000, 1000, 1)
    choice = client.get("/api/optimisation").json()["planets"][0]["army"]
    assert (choice["id"], choice["target"]) == ("rempart-de-fer", 23)


@pytest.mark.parametrize("stock", [None, -1, True, "?", float("nan")])
def test_unreadable_stock_is_not_a_zero_or_free_money(client, stock):
    p = colony()
    p.stock["fer"] = stock
    record(client.app.state.bot, p)
    row = client.get("/api/optimisation").json()["planets"][0]
    assert "fer" not in row["stock"]
    assert row["army"]["id"] is None
    assert row["building"]["status"] == "Stock inconnu"


def test_only_the_complete_stock_section_supplies_a_budget():
    head = [{"text": v} for v in ("Objet", "Nord", "Sud", "Total")]
    rows = [
        ["Caractéristiques"], ["Fer", "0", "0", "0"],
        ["Ressources en stock"], ["Fer", "304 653", "12", "304 665"],
        ["Cristal", "1 511 508", "—", "1 511 508"], ["Éther", "0", "25", "25"],
        ["Production quotidienne de ressources"], ["Fer", "916 349", "20", "916 369"],
        ["Installations minières"], ["Mine de fer", "29", "25", "54"],
        ["Unités terrestres"], ["Mineur", "0", "—", "0"],
    ]
    north, south = parse_inventory({"head": head, "rows": rows})
    assert north["stocks"] == {"fer": 304_653, "cristal": 1_511_508, "ether": 0}
    assert north["units"] == {"mineur": 0}
    assert "stocks" not in south and "mineur" not in south["units"]
    del rows[3]  # la production de fer ne remplace jamais le stock
    assert all("stocks" not in p for p in parse_inventory({"head": head, "rows": rows}))


def test_unreadable_api_headcounts_are_not_explicit_zeros():
    data = {"groundUnits": {"mineur": None, "pilote": -1, "spectre": True, "ingenieur": 1.5, "scientifique": 0}}
    row, = inventory_planets({"planets": [{"name": "Nord", **data}]})
    assert row["units"] == {"scientifique": 0}


def test_hybrid_first_miners_use_confirmed_zeros_only(client, monkeypatch):
    bot = client.app.state.bot
    client.put("/api/preferences", json={"engine": "hybrid"}).raise_for_status()
    a, b = colony("Nord"), colony("Sud")
    a.stock["fer"], b.stock["fer"] = 580_187, 853_318
    record(bot, a, b)
    for r, coords in zip(bot.supervisor.scanned_planets, ["A01 01 01", "B02 02 02"]):
        r["coords"] = coords
        bot.builder._states[r["name"]] = {"end": time.time() + 1200}
    bot.researcher._queue_end = time.time() + 1200
    rows = [{"name": r["name"], "coords": r["coords"], "levels": a.buildings, "units": {}}
            for r in bot.supervisor.scanned_planets]
    table = [{**r, "units": {"mineur": 0}} for r in reversed(rows)]

    async def api():
        return rows, {}

    async def browser():
        return table, TECH

    monkeypatch.setattr(bot.api_engine, "read_inventory", api)
    monkeypatch.setattr(bot.inventory_reader, "read", browser)

    def armies():
        planets, tech = client.portal.call(bot.engine.read_inventory)
        bot.inventory.set(planets, "manuel", tech)
        return [r["army"] for r in client.get("/api/optimisation").json()["planets"]]

    assert [(a["id"], a["target"]) for a in armies()] == [("mineur", 1933), ("mineur", 2844)]
    table[0]["coords"] = "B03 03 03"
    table[1]["units"] = {}
    assert all(a["status"] == "Effectifs inconnus" for a in armies())
    assert rows[0]["units"] == {}  # aucune modification du relevé original


def test_hybrid_keeps_api_counts_and_fills_gaps_from_the_real_table_layout(game_client, game, monkeypatch):
    bot = game_client.app.state.bot
    game.reset(empire_reversed=True, units={"0": {"Mineur": 0}, "1": {"Mineur": 23}})
    game_client.put("/api/preferences", json={"engine": "hybrid"}).raise_for_status()
    calls = []

    async def api_state(*, fresh):
        calls.append(fresh)
        return {"planets": [
            {"name": "8-50-Concorde", "spatialLocation": {"address": "Z25 95 16"},
             "groundUnits": {"pilote": 77}, "buildings": {"mineFer": 14}},
            {"name": "6-79-Egide", "spatialLocation": {"address": "M69 38 06"}, "groundUnits": {}},
        ]}

    monkeypatch.setattr(bot.api_engine, "state", api_state)
    inv = game_client.post("/api/constructions/inventory/refresh").json()["inventory"]
    first, second = inv["planets"]
    assert first["levels"][IRON] == 14 and first["units"]["pilote"] == 77
    assert first["units"]["mineur"] == 0 and second["units"]["mineur"] == 23
    assert first["stocks"]["fer"] == 58_000_000 and second["stocks"]["fer"] == 4_121_000_000
    assert inv["researches"] and calls == [True] and not game.actions()


@pytest.mark.parametrize("mission", [True, False])
def test_missing_target_or_expedition_count_is_not_a_free_zero(client, mission):
    bot = client.app.state.bot
    p = colony()
    del p.units["rempart-de-fer"]
    if mission:
        bot.explorations.replace({"method": "PILLARS", "composition": "manual", "copies": 2,
                                  "units": {"Rempart de Fer": 10}}, [p.name])
        bot.scheduler.store.update("explorations", {"enabled": True, "min_minutes": 5, "max_minutes": 8})
    else:
        bot.populations.replace({"queue": [
            {"population": "rempart-de-fer", "planets": [], "mode": "target", "amount": 20},
        ]})
    record(bot, p)
    assert client.get("/api/optimisation").json()["planets"][0]["army"]["status"] == "Effectif inconnu"
    p.units["rempart-de-fer"] = 0
    record(bot, p)
    army = client.get("/api/optimisation").json()["planets"][0]["army"]
    assert (army["id"], army["target"]) == ("rempart-de-fer", 20)


def test_missing_lower_priority_does_not_replace_a_confirmed_fixed_order(client):
    bot = client.app.state.bot
    p = colony()
    record(bot, p)
    bot.populations.replace({"queue": [
        {"population": "mineur", "planets": [], "mode": "fixed", "amount": 250},
        {"population": "pilote", "planets": [], "mode": "target", "amount": 40},
    ]})
    proposal = client.get("/api/optimisation").json()["planets"][0]["army"]
    assert (proposal["id"], proposal["target"]) == ("mineur", 250)


def test_partial_administration_reading_identifies_missing_miners_and_keeps_other_options():
    p = colony()
    p.units = {"pilote": 1}
    unknown = army(p, TECH, p.stock, False, None)
    assert unknown["status"] == "Effectif inconnu" and "Mineur" in unknown["reason"]
    p.units["ingenieur"] = 499_999
    work = building(p, TECH, False)
    alternate = army(p, TECH, p.stock, False, work)
    assert (alternate["id"], alternate["target"]) == ("ingenieur", 1)
    p.units["mineur"] = 0
    assert army(p, TECH, p.stock, False, work)["id"] == "mineur"
    p.units["mineur"] = 1_000_000
    assert army(p, TECH, p.stock, False, None)["status"] == "En réserve"


def test_fallback_costs_and_science_use_inventory_without_mixing_readings(client, monkeypatch):
    bot = client.app.state.bot
    p = colony(iron=30)
    p.stock = {"fer": 3_900_000, "cristal": 4_100_000, "ether": 2_400_000}
    record(bot, p)
    bot.supervisor.scanned_planets[0]["stock_source"] = "menu"
    bot.transporter.bookings[p.name] = ("centrale-a-impulsion", 1)
    monkeypatch.setattr(bot.minings, "tracked", lambda: [{"phase": "extraction"}] * 3)
    url = "/api/optimisation"
    pending = client.get(url).json()
    assert pending["warnings"] and pending["research"]["status"] == "À confirmer"
    stocks = {"fer": 304_653, "cristal": 1_511_508, "ether": 1_479_012}
    bot.inventory.set([{"name": p.name, "levels": p.buildings, "units": p.units, "stocks": stocks}], "manuel", TECH)
    checked = client.get(url).json()
    assert checked["stocks_at"] == checked["inventory_at"]
    assert checked["planets"][0]["stock"] == stocks
    assert any("divergent" in message for message in checked["warnings"])
    assert checked["planets"][0]["building"]["status"] == "À confirmer"
    assert checked["research"]["id"] == "forage-orbital" and checked["research"]["status"] == "À financer"
    assert checked["research"]["lacks"] == {"fer": 1_177_600 + 900 + 1012 * 300 - 304_653}
    assert checked["planets"][0]["army"]["target"] == 1012
    assert checked["planets"][0]["army"]["status"] == "À confirmer"
    # Un inventaire plus ancien ne doit pas recouvrir un nouveau scan direct.
    bot.supervisor.scan_at = time.time()
    bot.supervisor.scanned_planets[0]["stock_source"] = "api"
    current = client.get(url).json()
    assert current["planets"][0]["stock"] == p.stock
    assert not current["warnings"] and current["research"]["status"] == "Finançable"


def test_browser_fallback_423_uses_the_matching_empire_column(game_client, game, monkeypatch):
    bot = game_client.app.state.bot
    game_client.put("/api/preferences", json={"engine": "hybrid"}).raise_for_status()

    async def unavailable(*, fresh):
        raise GameUiError("l'API du jeu a répondu 423")

    monkeypatch.setattr(bot.api_engine, "state", unavailable)
    before = game.actions()
    scan = game_client.post("/api/planets/scan").json()
    assert not scan["error"] and scan["planets"][0]["stock_source"] == "menu"
    game.reset(empire_reversed=True, stocks={"0": {"Fer": 304_653}, "1": {"Fer": 4_121_000_000}})
    inv = game_client.post("/api/constructions/inventory/refresh").json()["inventory"]
    assert not inv["error"] and inv["planets"][0]["name"] == scan["planets"][-1]["name"]
    advice = game_client.get("/api/optimisation").json()
    assert [r["stock"]["fer"] for r in advice["planets"]] == [304_653, 4_121_000_000, 7_300_000]
    assert len(advice["warnings"]) == 1 and scan["planets"][0]["name"] in advice["warnings"][0]
    assert scan["planets"][1]["name"] not in advice["warnings"][0]
    assert game.actions() == before


def test_incomplete_stock_confirmation_is_local_and_never_blends_resource_amounts(client):
    bot = client.app.state.bot
    a, b = colony("Nord"), colony("Sud")
    record(bot, a, b)
    for r in bot.supervisor.scanned_planets:
        r["stock_source"] = "menu"
    north, south = reversed(bot.inventory.get()["planets"])
    north["stocks"] = {"fer": 1, "cristal": 0}
    south["stocks"] = {**b.stock, "fer": b.stock["fer"] - 50}
    bot.inventory.set([south, north], "manuel", TECH)
    result = client.get("/api/optimisation").json()
    first, second = result["planets"]
    assert first["stock"] == a.stock and first["building"]["status"] == "À confirmer"
    assert second["stock"] == south["stocks"] and second["building"]["status"] == "Finançable"
    assert result["stocks_at"] == bot.supervisor.scan_at
    assert len(result["warnings"]) == 1 and "Nord" in result["warnings"][0]


@pytest.mark.parametrize(("delay", "before", "after", "warn"), [
    (60, 100, 89, True), (60, 100, 90, False), (60, 1, 0, False), (61, 100, 89, False),
])
def test_stock_warning_tolerates_rounding_or_elapsed_time(client, delay, before, after, warn):
    bot = client.app.state.bot
    p = colony()
    p.stock["fer"] = before
    record(bot, p)
    stocks = {**p.stock, "fer": after}
    bot.inventory.set([{"name": p.name, "levels": p.buildings, "units": p.units, "stocks": stocks}], "manuel", TECH)
    bot.supervisor.scan_at = bot.inventory.get()["read_at"] - delay
    result = client.get("/api/optimisation").json()
    assert result["planets"][0]["stock"] == stocks
    assert bool(result["warnings"]) == warn

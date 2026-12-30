"""Conseils économiques sur les seuls relevés d'une instance."""

import time

import pytest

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
    bot.supervisor.scanned_planets = [{"name": p.name, **p.stock} for p in planets]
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
    assert building(p, TECH, False).key == IRON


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
    assert row["building"]["status"] == "Chantier en cours"
    assert result["research"]["id"] == "forage-orbital"
    assert (row["army"]["id"], row["army"]["target"]) == ("scientifique", 3)
    p.stock["fer"] -= 600
    assert advise([p], TECH, Activity(minings=3))["planets"][0]["army"]["status"] == "Épargner"


def test_administration_depends_on_lab_workload_and_caps():
    p = colony()
    work = building(p, TECH, False)
    assert army(p, TECH, p.stock, False, work)["id"] == "mineur"
    assert army(p, TECH, p.stock, True, work)["id"] == "scientifique"
    p.cards[work.key] = {"duration_s": 86_400}
    assert army(p, TECH, p.stock, False, work)["id"] == "ingenieur"
    p.units["ingenieur"] = 499_999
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
    assert recommendation()["status"] == "En formation"


def test_pending_work_and_existing_supply_booking(client):
    bot = client.app.state.bot
    p = colony()
    record(bot, p)
    bot.roi.set({p.name: {IRON: {"level": 29, "pending": 1, "costs": {"fer": 900, "cristal": 200}}}})
    url = "/api/optimisation"
    assert client.get(url).json()["planets"][0]["building"]["status"] == "Chantier en cours"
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

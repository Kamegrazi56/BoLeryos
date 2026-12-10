"""ROI des constructions : formules du jeu, équivalent Fer, tri des lignes, relevé des coûts sur le faux jeu."""

import json

import pytest

from app.roi import PRODUCER_IDS, build_rows, energy_use, fer_value, production, row_for, tier
from app.roi_reader import RoiStore, parse_cards

MINE = PRODUCER_IDS["mine-de-fer"]
CRISTAL = PRODUCER_IDS["extracteur-de-cristal"]
ETHER = PRODUCER_IDS["synthetiseur-d-ether"]


# ------------------------------------------------------------------------------ formules du jeu
def test_production_follows_the_game_formula_without_tier():
    assert production(MINE, 1) == pytest.approx(33 * 1.1)
    assert production(MINE, 10) == pytest.approx(33 * 10 * 1.1**10)
    assert production(ETHER, 5) == pytest.approx(12.1 * 5 * 1.1**5)
    assert production(MINE, 0) == 0.0


def test_tiers_multiply_by_1_25_at_each_threshold_up_to_the_game_value_at_50():
    assert tier(19) == 1.0 and tier(20) == 1.25 and tier(30) == pytest.approx(1.5625)
    assert tier(50) == pytest.approx(2.44140625)  # la valeur citée par la fiche du jeu au niveau 50


def test_crossing_a_tier_makes_the_next_level_much_more_profitable():
    before, crossing = (row_for("A", MINE, {"level": level, "costs": {"fer": 1000.0}}, {}) for level in (18, 19))
    assert crossing["gain_fer_per_hour"] > 2 * before["gain_fer_per_hour"]


def test_energy_use_uses_the_building_coefficient():
    assert energy_use(MINE, 10) == pytest.approx(11 * 10 * 1.1**10)
    assert energy_use(ETHER, 10) == pytest.approx(22 * 10 * 1.1**10)


# ------------------------------------------------------------------------------ équivalent Fer
def test_costs_are_converted_with_the_game_values():
    assert fer_value({"fer": 100.0, "cristal": 100.0, "ether": 100.0}) == pytest.approx(550.0)  # 1 + 1,5 + 3
    assert fer_value({"fer": 100.0, "cristal": None}) is None  # montant illisible : pas de chiffre inventé


# ------------------------------------------------------------------------------ une ligne
def test_row_compares_cost_and_production_gain_in_iron_equivalent():
    row = row_for("Egide", CRISTAL, {"level": 10, "pending": 0, "costs": {"fer": 1000.0, "cristal": 400.0}}, {})
    gain = (production(CRISTAL, 11) - production(CRISTAL, 10)) * 1.5  # le Cristal vaut 1,5 Fer
    assert row["cost_fer"] == pytest.approx(1000 + 400 * 1.5)
    assert row["gain_fer_per_hour"] == pytest.approx(gain)
    assert row["payback_hours"] == pytest.approx(1600 / gain)
    assert (row["level"], row["next_level"]) == (10, 11)


def test_the_extraction_research_raises_the_gain_by_8_percent_per_level():
    card = {"level": 10, "costs": {"fer": 1000.0}}
    plain = row_for("A", MINE, card, {})["gain_fer_per_hour"]
    assert row_for("A", MINE, card, {"extraction-du-fer": 9})["gain_fer_per_hour"] == pytest.approx(plain * 1.72)
    assert row_for("A", MINE, card, {"extraction-cristalline": 9})["gain_fer_per_hour"] == pytest.approx(plain)  # une autre ressource


def test_levels_already_queued_move_the_starting_level_up():
    row = row_for("A", MINE, {"level": 38, "pending": 1, "costs": {"fer": 1000.0}}, {})
    assert (row["level"], row["next_level"]) == (39, 40)


@pytest.mark.parametrize("card", [{"level": None, "costs": {"fer": 1.0}}, {"level": 5, "costs": {}}, {"level": 5, "costs": {"fer": None}}])
def test_an_unreadable_card_gives_no_row(card):
    assert row_for("A", MINE, card, {}) is None


def test_rows_are_sorted_from_fastest_to_slowest_payback_and_ignore_other_buildings():
    planets = {
        "Egide": {"mine-de-fer": {"level": 20, "costs": {"fer": 9e6}}, "caserne": {"level": 3, "costs": {"fer": 1.0}}},
        "Concorde": {"mine-de-fer": {"level": 20, "costs": {"fer": 1e6}}},
    }
    rows = build_rows(planets, {})
    assert [r["planet"] for r in rows] == ["Concorde", "Egide"]
    assert all(r["building"] == "mine-de-fer" for r in rows)


# ------------------------------------------------------------------------------ lecture des cartes et sauvegarde
RAW = [
    {"name": "Mine de Fer", "level": 38, "pending": 1, "costs": {"Fer": "137.251M", "Cristal": "34.313M"}, "duration": "9h 3m"},
    {"name": "Synthétiseur d'Éther", "level": 34, "pending": 0, "costs": {"Fer": "67.778M", "Cristal": "22.593M"}, "duration": "1h 10m"},
    {"name": "Caserne", "level": 3, "pending": 0, "costs": {"Fer": "1"}, "duration": ""},
]


def test_cards_are_read_into_amounts_and_unknown_buildings_are_dropped():
    cards = parse_cards(RAW)
    assert set(cards) == {"mine-de-fer", "synthetiseur-d-ether"}
    assert cards["mine-de-fer"]["costs"] == {"fer": 137.251e6, "cristal": 34.313e6}
    assert (cards["mine-de-fer"]["level"], cards["mine-de-fer"]["pending"]) == (38, 1)
    assert cards["mine-de-fer"]["duration_s"] == 9 * 3600 + 3 * 60


def test_store_keeps_the_last_reading_on_disk_and_survives_a_broken_file(tmp_path):
    store = RoiStore(str(tmp_path))
    store.set({"Egide": parse_cards(RAW)})
    assert RoiStore(str(tmp_path)).get()["planets"]["Egide"]["mine-de-fer"]["level"] == 38
    (tmp_path / "construction_roi.json").write_text("{pas du json", encoding="utf8")
    assert RoiStore(str(tmp_path)).get()["planets"] == {}


def test_a_failed_reading_keeps_the_previous_table_with_the_reason(tmp_path):
    store = RoiStore(str(tmp_path))
    store.set({"Egide": parse_cards(RAW)})
    store.set_error("Relevé impossible : test")
    assert store.get()["error"] == "Relevé impossible : test" and "Egide" in store.get()["planets"]
    assert "error" not in json.loads((tmp_path / "construction_roi.json").read_text(encoding="utf8"))


# ------------------------------------------------------------------------------ sur le faux jeu
def test_reading_visits_each_planet_and_never_clicks_upgrade(game_client, game):
    assert len(game_client.post("/api/planets/scan").json()["planets"]) == 3
    bot = game_client.app.state.bot
    found = game_client.portal.call(bot.roi_reader.scan)
    assert len(found) == 3
    mine = next(iter(found.values()))["mine-de-fer"]
    assert mine["level"] == 40 and mine["costs"]["fer"] == pytest.approx(201.765e6) and mine["duration_s"] == 26 * 3600
    assert [a for a in game.actions() if a["kind"] == "building"] == []  # lecture seule


def test_the_api_returns_sorted_rows_after_a_refresh(game_client, game):
    assert len(game_client.post("/api/planets/scan").json()["planets"]) == 3
    assert game_client.get("/api/constructions").json()["roi"]["rows"] == []  # rien relevé : pas de ligne
    reply = game_client.post("/api/constructions/roi/refresh")
    assert reply.status_code == 200, reply.text
    roi = reply.json()["roi"]
    assert roi["error"] == "" and roi["read_at"]
    assert len(roi["rows"]) == 9  # 3 planètes × 3 mines
    paybacks = [r["payback_hours"] for r in roi["rows"]]
    assert paybacks == sorted(paybacks)

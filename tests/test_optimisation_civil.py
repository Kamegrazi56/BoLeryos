"""Ravitaillement automatique par les vaisseaux civils du faux jeu."""

from fastapi.testclient import TestClient

from app.api_engine import model_infos
from app.optimisation_fleet import civil_models
from tests.conftest import GameHandle
from tests.test_optimisation_autonomy import _pilot_game
from tests.test_optimisation_pilot import EAST, NORTH


def _flights(game: GameHandle) -> list[dict]:
    return [action for action in game.actions() if action["kind"] == "transport"]


def test_five_civilians_at_donor_only_two_needed(game_client: TestClient, game: GameHandle) -> None:
    bot = _pilot_game(game_client, game)
    bot.supervisor.scanned_models = [{"name": "Transporteur II", "kind": "civil"}]
    game.set_exp(units={"1": {"FLEET": {"Transpo Civil III": 5}}}, fleet_models={
        "Transpo Civil III": {"kind": "Civil", "capacity": 100_000_000},
        "Transporteur II": {"kind": "Militaire", "capacity": 500_000_000},
        ">Lentus": {"kind": "", "capacity": 500_000_000},
    })
    game_client.portal.call(bot.builder.run_pass)
    flight, = _flights(game)
    assert (flight["planet"], flight["target"], flight["method"]) == (EAST, NORTH, "FLEET")
    assert flight["units"] == {"Transpo Civil III": 2}
    assert flight["cargo"] == {"Fer": 143_765_000, "Cristal": 28_081_000}


def test_new_civil_models_can_share_the_load(game_client: TestClient, game: GameHandle) -> None:
    bot = _pilot_game(game_client, game)
    game.set_exp(fleet_models={"Transporteur II": {"kind": "Militaire", "capacity": 500_000_000}})
    game_client.portal.call(bot.builder.run_pass)
    assert not _flights(game)
    assert "Aucun modèle civil" in bot.optimisation.deliveries[NORTH]["message"]

    game.set_exp(units={"1": {"FLEET": {"Aurore": 5, "Transpo Guerre": 1}}}, fleet_models={
        "Aurore": {"kind": "Civil", "capacity": 50_000_000},
        "Transpo Guerre": {"kind": "Civil", "capacity": 130_000_000},
    })
    game_client.portal.call(bot.builder.run_pass)
    flight, = _flights(game)
    assert flight["units"] == {"Aurore": 1, "Transpo Guerre": 1}


def test_free_space_is_measured_again_after_an_upgrade(game_client: TestClient, game: GameHandle) -> None:
    bot = _pilot_game(game_client, game)
    # Deux voyages de trois vaisseaux couvriraient le manque sans les 480 m³ d'équipage.
    game.set_exp(fleet_models={"Transporteur II": {"kind": "Civil", "capacity": 28_641_000}})
    game_client.portal.call(bot.builder.run_pass)
    assert not _flights(game)
    assert "Soutes ou surplus insuffisants" in bot.optimisation.deliveries[NORTH]["message"]

    game.set_exp(fleet_models={"Transporteur II": {"kind": "Civil", "capacity": 200_000_000}})
    game_client.portal.call(bot.builder.run_pass)
    flight, = _flights(game)
    assert flight["units"] == {"Transporteur II": 1}


def test_current_holds_and_counts_before_departure(game_client: TestClient, game: GameHandle) -> None:
    bot = game_client.app.state.bot
    fleet = bot.optimisation_fleet
    models = {
        "Aurore": {"kind": "Civil", "capacity": 80_000_000},
        "Orion": {"kind": "Civil", "capacity": 20_000_000},
        "Atlas": {"kind": "Civil", "capacity": 10_000_000},
    }
    game.set_exp(fleet_models=models, units={"0": {"FLEET": {"Aurore": 1, "Orion": 2, "Atlas": 3}}})
    fleet._civil_models = civil_models(game_client.portal.call(bot.engine.scan_models))
    game_client.portal.call(fleet._open_transport, "FLEET")
    _, initial = game_client.portal.call(fleet._fleet_holds)
    assert list(initial) == ["Aurore", "Orion", "Atlas"]

    models["Atlas"]["capacity"] = 100_000_000
    game.set_exp(fleet_models=models, units={"0": {"FLEET": {"Aurore": 0, "Atlas": 1}}})
    game_client.portal.call(fleet._open_transport, "FLEET")
    available, holds = game_client.portal.call(fleet._fleet_holds, list(initial))
    assert available == {"Aurore": 0, "Orion": 2, "Atlas": 1}
    assert list(holds.items()) == [("Atlas", 99_999_520), ("Orion", 19_999_520)]


def test_api_role_and_ambiguous_names() -> None:
    state = {"activePlanetId": "p", "planets": [{
        "id": "p", "name": NORTH, "spatialLocation": {"address": "K64 12 34"}, "ships": {},
        "shipModels": [
            {"id": "a", "name": "L’Aube", "role": "civilian", "kind": "component"},
            {"id": "b", "name": "Transporteur", "role": "military", "kind": "component"},
            {"id": "c", "name": "Civil III", "kind": "component"},
        ],
    }]}
    models = model_infos(state)
    assert civil_models(models) == {"l'aube"}
    assert not civil_models(models + [{"name": "L'Aube", "kind": "militaire"}])


def test_stock_ambiguous_row_and_full_hold_are_unusable(game_client: TestClient) -> None:
    fleet = game_client.app.state.bot.optimisation_fleet
    fleet._civil_models = {"atlas", "orion", "aurore"}
    game_client.portal.call(fleet.page.set_content, """
        <main>
          <div>Stock : 5<input aria-label="Quantité Atlas"></div>
          <div>Disponibles : 4<input aria-label="Quantité Orion"></div>
          <div>Disponibles : 2<input aria-label="Quantité ORION"></div>
          <div>Disponibles : 3<input aria-label="Quantité Aurore"></div>
          <span>Capacité de soute</span><span>480 m³</span><span>Espace libre : 0 m³</span>
        </main>
    """)
    available, holds = game_client.portal.call(fleet._fleet_holds)
    assert available == {"Aurore": 3}
    assert not holds

"""Exploration par les Piliers en composition automatique (GRAZI-224) : quantités calculées pour atteindre le plafond de gains."""

import pytest

from app.exploration_auto import Unit, plan_quantities
from app.explorations import ExplorationError, describe_send, validate

CONCORDE = "8-50-Concorde"
BASE = {"method": "PILLARS", "composition": "auto", "model": "", "units": {}, "auto_units": ["Soldat", "Grand Transporteur"],
        "copies": 1, "duration": 1, "planets": [CONCORDE], "per_planet": False}
# Valeurs mesurées sur Kael le 10/12/2026 (Colonie 6) : poids puis fret d'UNE unité
KAEL = [Unit("Soldat", 20616, 7, 0), Unit("Grand Transporteur", 25, 13000, 123000), Unit("Petit Transporteur", 10, 4500, 24600)]
CAP = 919262


def _totals(plan, units):
    by = {u.name: u for u in units}
    return sum(q * by[n].weight for n, q in plan.items()), sum(q * by[n].cargo for n, q in plan.items())


def _set(client, **patch):
    body = {**BASE, **patch}
    body["planets"] = [{"name": p, "copies": body["copies"]} for p in body["planets"]]
    res = client.put("/api/explorations", json=body)
    assert res.status_code == 200, res.text


def _scan(client):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3


def _run(client):
    return client.portal.call(client.app.state.bot.explorer.run_pass)


def _launched(game):
    return [a for a in game.actions() if a["kind"] == "exploration"]


# ------------------------------------------------------------------------------ calcul
def test_the_plan_reaches_the_cap_with_enough_weight_and_cargo_and_never_exceeds_the_stock():
    plan, why = plan_quantities(CAP, 2, KAEL)
    assert why == ""
    weight, cargo = _totals(plan, KAEL)
    assert weight * 2 >= CAP and cargo >= CAP
    assert all(q <= next(u.available for u in KAEL if u.name == n) for n, q in plan.items())


def test_the_plan_sends_only_what_is_needed():
    plan, _ = plan_quantities(100_000, 2, KAEL)  # petit plafond : quelques unités suffisent
    weight, cargo = _totals(plan, KAEL)
    assert weight * 2 >= 100_000 and cargo >= 100_000
    assert weight * 2 < 100_000 + 2 * 13000 and cargo < 100_000 + 123000  # pas plus d'une unité de dépassement


def test_authorized_units_are_the_only_ones_used():
    plan, _ = plan_quantities(CAP, 2, [KAEL[0], KAEL[1]])
    assert set(plan) <= {"Soldat", "Grand Transporteur"}


def test_the_plan_refuses_when_the_cap_cannot_be_reached():
    plan, why = plan_quantities(CAP, 2, [KAEL[0]])  # des Soldats seuls : poids insuffisant et aucun fret
    assert plan == {} and "plafond non atteignable" in why and "fret 0" in why
    plan, why = plan_quantities(CAP, 2, [KAEL[1]])  # 25 Grands Transporteurs : le fret suffit mais pas le poids
    assert plan == {} and "plafond non atteignable" in why


def test_the_plan_ignores_units_without_stock_or_weight_and_unreadable_values():
    assert plan_quantities(CAP, 2, [Unit("Soldat", 0, 7, 0)])[0] == {}
    assert "illisible" in plan_quantities(0, 2, KAEL)[1] and "illisible" in plan_quantities(CAP, 0, KAEL)[1]


# ------------------------------------------------------------------------------ réglages
def test_the_automatic_composition_needs_pillars_and_allowed_units():
    ok = validate({**BASE, "planets": []})
    assert ok["composition"] == "auto" and ok["auto_units"] == ["Soldat", "Grand Transporteur"]
    with pytest.raises(ExplorationError, match="Piliers seulement"):
        validate({**BASE, "method": "FLEET", "planets": []})
    with pytest.raises(ExplorationError, match="au moins une unité autorisée"):
        validate({**BASE, "auto_units": [], "planets": []})
    with pytest.raises(ExplorationError, match="non autorisée en exploration par les Piliers : Recycleur I"):
        validate({**BASE, "auto_units": ["Recycleur I"], "planets": []})


def test_the_summary_says_the_quantities_are_calculated():
    assert "plafond de gains" in describe_send(validate({**BASE, "planets": []})) and "Soldat" in describe_send(validate({**BASE, "planets": []}))


def test_old_settings_without_allowed_units_still_load():
    old = {k: v for k, v in BASE.items() if k != "auto_units"}
    assert validate({**old, "composition": "manual", "units": {"Soldat": 5}, "planets": []})["auto_units"] == []


# ------------------------------------------------------------------------------ lancement sur le faux jeu
def test_an_automatic_exploration_sends_enough_to_reach_the_cap(game_client, game):
    _scan(game_client)
    _set(game_client)
    assert "1 lancement(s)" in _run(game_client)
    (action,) = _launched(game)
    weights = {"Soldat": (7, 0), "Grand Transporteur": (13000, 123000)}
    weight = sum(q * weights[n][0] for n, q in action["units"].items())
    cargo = sum(q * weights[n][1] for n, q in action["units"].items())
    assert weight * 2 >= CAP and cargo >= CAP and set(action["units"]) <= set(weights)
    assert not [a for a in game.actions() if a["kind"] == "forbidden"]


def test_with_several_copies_each_exploration_fits_in_the_stock(game_client, game):
    _scan(game_client)
    _set(game_client, copies=3)
    assert "1 lancement(s)" in _run(game_client)
    (action,) = _launched(game)
    assert action["copies"] == 3  # le faux jeu refuse un lancement dont quantité × copies dépasse le stock
    assert action["units"]["Grand Transporteur"] * 3 <= 43025


def test_a_planet_that_cannot_reach_the_cap_is_skipped_and_nothing_is_launched(game_client, game):
    _scan(game_client)
    _set(game_client)
    game.set_exp(units={"0": {"PILLARS": {"Soldat": 10, "Grand Transporteur": 1}}})
    result = _run(game_client)
    assert "0 lancement(s)" in result and "1 planète(s) sautée(s)" in result
    assert _launched(game) == []
    assert any("plafond non atteignable" in e["msg"] for e in client_events(game_client))


def test_a_lower_cap_gives_a_smaller_send(game_client, game):
    _scan(game_client)
    game.set_exp(cap=200_000)
    _set(game_client)
    _run(game_client)
    (action,) = _launched(game)
    assert action["units"].get("Grand Transporteur", 0) * 123000 >= 200_000 and sum(action["units"].values()) < 60_000


def client_events(client):
    return client.app.state.bot.events(50)

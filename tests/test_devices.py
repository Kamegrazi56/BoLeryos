"""Appareils spé : produire une quantité (une ou plusieurs fois) ou garder une quantité minimum sur la planète (GRAZI-241)."""

import asyncio

import pytest

from app.devices import DEVICES
from app.features import FEATURES

CONCORDE = "8-50-Concorde"
EGIDE = "6-79-Egide"
STRATE = "9-169-Strate"


def _bot(client):
    return client.app.state.bot


def _scan(client):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3


def _set(client, queue):
    res = client.put("/api/devices", json={"queue": queue})
    assert res.status_code == 200, res.text


def _line(item, mode, amount=0, planets=(), repeat=True):
    return {"item": item, "mode": mode, "amount": amount, "planets": list(planets), "repeat": repeat}


def _run(client):
    return client.portal.call(_bot(client).device_producer.run_pass)


def _made(game):
    return [(a["planet"], a["name"], a["qty"]) for a in game.actions() if a["kind"] == "production" and a["section"] == "specialized"]


def _queue(client):
    return client.get("/api/devices").json()["settings"]["queue"]


# ------------------------------------------------------------------------------ catalogue et API
def test_the_feature_exists_after_the_components_and_an_empty_list_does_nothing(game_client):
    ids = [f.id for f in FEATURES]
    assert ids.index("components") < ids.index("devices") < ids.index("explorations")
    feature = next(f for f in FEATURES if f.id == "devices")
    assert "rien à faire" in asyncio.run(feature.run(_bot(game_client)))


def test_the_api_lists_the_devices_and_saves_the_lines(game_client):
    data = game_client.get("/api/devices").json()
    assert [d["label"] for d in data["devices"]] == [d.label for d in DEVICES] and data["settings"] == {"queue": []}
    assert data["inventory"]["counts"] == {} and data["inventory"]["reading"] is False
    line = _line("sonde-spatiale", "fixed", 3, [EGIDE], repeat=False)
    _set(game_client, [line])
    assert _queue(game_client) == [line]


def test_the_api_refuses_bad_lines_in_french_and_a_foreign_origin(game_client):
    res = game_client.put("/api/devices", json={"queue": [_line("canon-laser", "max")]})
    assert res.status_code == 422 and "appareil inconnu" in " ".join(res.json()["detail"])
    res = game_client.put("/api/devices", json={"queue": [_line("sonde-spatiale", "fixed", 0)]})
    assert res.status_code == 422 and "quantité" in " ".join(res.json()["detail"])
    assert game_client.put("/api/devices", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert game_client.post("/api/devices/inventory/refresh", headers={"Origin": "http://evil.example"}).status_code == 403


# ------------------------------------------------------------------------------ fonctionnement 1 : une quantité à construire
def test_drilling_shuttle_stock_and_minimum(game_client, game) -> None:
    _scan(game_client)
    item = "navette-de-forage"
    devices = game_client.get("/api/devices").json()["devices"]
    assert [d["label"] for d in devices if d["id"] == item] == ["Navette de forage"]
    inventory = game_client.post("/api/devices/inventory/refresh").json()["inventory"]
    assert inventory["counts"][CONCORDE][item] == 2
    _set(game_client, [_line(item, "target", 5, [CONCORDE])])
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Navette de forage", 3)]


def test_a_quantity_is_built_once_on_the_chosen_planet_then_the_line_leaves(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "fixed", 5, [CONCORDE], repeat=False)])
    assert "5 × Sonde Spatiale sur 8-50-Concorde" in _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 5)]
    assert _queue(game_client) == []  # « une seule fois » faite : la ligne disparaît
    assert "rien à faire" in _run(game_client)


def test_a_repeated_quantity_stays_in_the_list_and_is_built_again_at_the_next_pass(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("drone-terrestre", "fixed", 2, [EGIDE], repeat=True)])
    _run(game_client)
    assert len(_queue(game_client)) == 1
    _bot(game_client).device_producer._cooldown.clear()  # le délai de fabrication présumé est passé
    _run(game_client)
    assert _made(game) == [(EGIDE, "Drone Terrestre", 2), (EGIDE, "Drone Terrestre", 2)]


def test_max_builds_what_the_planet_can_pay(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("grand-transporteur", "max", planets=[STRATE], repeat=False)])
    _run(game_client)
    made = _made(game)
    assert len(made) == 1 and made[0][0] == STRATE and made[0][2] >= 1


def test_one_line_for_every_planet_when_none_is_chosen_and_the_listed_planet_wins(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "fixed", 3, [EGIDE]), _line("sonde-spatiale", "fixed", 7)])
    _run(game_client)
    assert [(p, q) for p, _, q in _made(game)] == [(CONCORDE, 7), (EGIDE, 3), (STRATE, 7)]


# ------------------------------------------------------------------------------ fonctionnement 2 : une quantité minimum sur la planète
def test_a_minimum_builds_only_what_is_missing(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE])])  # 3 987 au départ
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 13)]
    assert [(ln["item"], ln["amount"]) for ln in _queue(game_client)] == [("sonde-spatiale", 4000)]  # GRAZI-269 : le nombre reste réglé


def test_a_minimum_already_reached_builds_nothing(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "target", 3000, [CONCORDE])])
    assert "rien" in _run(game_client)
    assert _made(game) == []


def test_a_minimum_stays_and_the_bot_does_nothing_while_it_is_reached(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE])])
    _run(game_client)
    game.complete()  # les 13 unités commandées arrivent : 4 000 sur la planète
    _bot(game_client).device_producer._cooldown.clear()
    assert "rien" in _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 13)] and len(_queue(game_client)) == 1


def test_the_units_already_ordered_are_counted_so_nothing_is_ordered_twice(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE])])
    _run(game_client)
    _bot(game_client).device_producer._cooldown.clear()  # même sans délai d'attente, la commande en cours est comptée
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 13)]


def test_the_bot_tops_up_again_when_the_count_falls_below_the_minimum(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE])])
    _run(game_client)
    game.complete()
    producer = _bot(game_client).device_producer
    producer._cooldown.clear()
    producer._pending.clear()
    game.set_prod(0, "Sonde Spatiale", owned=3990)  # des sondes ont été perdues
    game_client.portal.call(producer.page.reload)  # la page du faux jeu ne se met à jour qu'au rechargement
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 13), (CONCORDE, "Sonde Spatiale", 10)]
    assert len(_queue(game_client)) == 1


def test_an_old_saved_minimum_is_kept_too(game_client, game):
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE], repeat=False)])  # ancien format : « une seule fois »
    assert _queue(game_client)[0]["repeat"] is True


def test_the_other_lists_still_drop_a_reached_target():
    from app.quantities import LineSpec, validate

    spec = LineSpec("x.json", "composant", frozenset({"a"}))
    assert validate(spec, {"queue": [_line("a", "target", 5)]})["queue"][0]["repeat"] is False


def test_each_planet_is_compared_with_its_own_count(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("drone-terrestre", "target", 10400)])  # 10 382 au départ sur chaque planète
    _run(game_client)
    assert [(p, q) for p, _, q in _made(game)] == [(CONCORDE, 18), (EGIDE, 18), (STRATE, 18)]


# ------------------------------------------------------------------------------ effectifs et relevé
def test_the_counts_are_noted_at_each_pass_and_by_the_manual_survey(game_client, game):
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "target", 3000, [CONCORDE])])
    _run(game_client)
    counts = game_client.get("/api/devices").json()["inventory"]["counts"]
    assert counts[CONCORDE]["sonde-spatiale"] == 3987 and counts[CONCORDE]["drone-terrestre"] == 10382
    assert EGIDE not in counts  # le passage n'a visité que la planète de la ligne
    data = game_client.post("/api/devices/inventory/refresh").json()["inventory"]
    assert set(data["counts"]) == {CONCORDE, EGIDE, STRATE} and data["source"] == "manuel" and data["error"] == ""
    assert game.actions() == []  # le relevé ne produit rien


def test_the_survey_is_refused_with_a_reason_outside_a_game(game_client):
    bot = _bot(game_client)
    bot._manual = True
    data = game_client.post("/api/devices/inventory/refresh").json()["inventory"]
    assert "contrôle manuel" in data["error"].lower() and data["counts"] == {}


@pytest.mark.parametrize("item", [d.id for d in DEVICES])
def test_every_catalog_device_is_accepted_in_a_line(game_client, item):
    _set(game_client, [_line(item, "max")])
    assert _queue(game_client)[0]["item"] == item


# ------------------------------------------------------------------------------ file de production et explorations (GRAZI-294)
def _journal(client) -> str:
    return " | ".join(e["msg"] for e in _bot(client).events(200))


def test_the_production_queue_of_the_page_is_counted_even_after_a_restart(game_client, game):
    game.reset(slow_build=True)  # comme le vrai jeu : le stock n'augmente qu'à la fin de la production
    _scan(game_client)
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE])])
    _run(game_client)  # 13 lancées : elles restent dans la file du jeu
    producer = _bot(game_client).device_producer
    producer._cooldown.clear()
    producer._pending.clear()  # redémarrage du bot : sa mémoire des lancements est perdue, la file du jeu reste
    game_client.portal.call(producer.page.reload)  # la page du faux jeu ne se met à jour qu'au rechargement
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 13)]


def test_the_devices_gone_exploring_count_for_their_planet(game_client, game):
    _scan(game_client)
    game.set_exp(active=2, away_cards=[
        {"origin": CONCORDE, "units": 10, "composition": {"Sonde Spatiale": 10}},
        {"units": 8, "composition": {"Sonde Spatiale": 8}},
    ])
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE])])  # 3 987 sur place + 10 en exploration
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 3)]
    journal = _journal(game_client)
    assert "partis en exploration, comptés dans les minimums : 10 Sonde Spatiale (8-50-Concorde)" in journal
    assert "1 exploration(s) en cours dont la planète de départ est inconnue" in journal


def test_an_exploration_from_an_unknown_planet_is_not_counted_and_is_reported(game_client, game):
    _scan(game_client)
    game.set_exp(active=1, away_cards=[{"units": 10, "composition": {"Sonde Spatiale": 10}}])
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE])])
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Sonde Spatiale", 13)]
    assert "1 exploration(s) en cours dont la planète de départ est inconnue" in _journal(game_client)


@pytest.mark.parametrize(("active", "cards"), [
    (3, []),
    (1, [{"origin": CONCORDE, "units": 10, "composition": {"Sonde Spatiale": 8}}]),
])
def test_unreadable_explorations_hold_the_minimums_but_not_the_other_lines(game_client, game, active, cards):
    _scan(game_client)
    game.set_exp(active=active, away_cards=cards)
    _set(game_client, [_line("sonde-spatiale", "target", 4000, [CONCORDE]), _line("drone-terrestre", "fixed", 2, [CONCORDE])])
    _run(game_client)
    assert _made(game) == [(CONCORDE, "Drone Terrestre", 2)]
    assert "les quantités minimum attendent le prochain passage" in _journal(game_client)

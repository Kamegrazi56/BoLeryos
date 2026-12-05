"""Constructions : minuteur par planète (fin de file lue sur le jeu), planètes occupées non visitées, transport en route."""

import time

MINE = {"building": "mine-de-fer", "level": 45}  # seule Egide peut payer
CENTRALE = {"building": "centrale-energetique", "level": 30}  # Concorde peut payer ; Strate ne peut rien payer
MINE_CONCORDE = {"building": "mine-de-fer", "level": 41, "planet": "8-50-Concorde"}  # Concorde ne peut pas payer
EGIDE, CONCORDE, STRATE = "6-79-Egide", "8-50-Concorde", "9-169-Strate"
TESTO = "Testo Civil Transpo Destroy Def"


def _bot(client):
    return client.app.state.bot


def _scan(client):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3


def _run(client):
    return client.portal.call(_bot(client).builder.run_pass)


def _set(client, queue):
    assert client.put("/api/constructions", json={"planets": [], "queue": queue}).status_code == 200


def _built(game):
    return [(a["planet"], a["name"], a["level_after"]) for a in game.actions() if a["kind"] == "building"]


def test_a_launch_keeps_the_end_of_the_planets_queue(game_client, game):
    game.reset(queue_seconds=300)  # le jeu affiche « FILE D'ATTENTE (heure) » 5 min après chaque clic
    _scan(game_client)
    _set(game_client, [MINE, CENTRALE])
    _run(game_client)
    builder = _bot(game_client).builder
    assert len(_built(game)) == 2  # Concorde (centrale) et Egide (mine)
    assert abs(builder.next_due() - (time.time() + 300)) < 15  # l'heure du jeu, pas la durée de la carte (heures)
    logs = [e["msg"] for e in game_client.get("/api/status?limit=200").json()["logs"]]
    assert any("Construction lancée" in line and "(fin à " in line for line in logs)


def test_planets_with_a_running_construction_are_not_visited_again(game_client, game):
    game.reset(queue_seconds=300)
    _scan(game_client)
    _set(game_client, [MINE, CENTRALE])
    _run(game_client)
    _bot(game_client).builder._cooldown.clear()  # seule la fin de file lue sur le jeu doit empêcher la visite
    summary = _run(game_client)
    assert len(_built(game)) == 2  # rien de plus
    assert "2 planète(s) occupée(s)" in summary


def test_a_planet_is_visited_again_once_its_queue_has_ended(game_client, game):
    game.reset(queue_seconds=300)
    _scan(game_client)
    _set(game_client, [MINE])
    _run(game_client)
    builder = _bot(game_client).builder
    game.complete()  # la construction est finie dans le jeu
    builder._cooldown.clear()
    builder._states[EGIDE]["end"] = time.time() - 1  # l'heure de fin est passée
    client = game_client
    client.portal.call(_bot(client)._page.reload)
    _run(game_client)
    assert [b[2] for b in _built(game)] == [41, 42]  # niveau suivant lancé


def test_a_planet_that_cannot_pay_needs_the_players_timer(game_client, game):
    _scan(game_client)
    _set(game_client, [MINE])  # Concorde et Strate ne peuvent pas payer ; seule Egide lance
    game.reset()
    _scan(game_client)
    _set(game_client, [{"building": "mine-de-fer", "level": 45, "planet": STRATE}])
    _run(game_client)
    builder = _bot(game_client).builder
    assert builder.needs_loop() is True  # attend des ressources sans transport en route
    assert builder.next_due() is None


def test_a_finished_target_needs_nothing(game_client, game):
    _scan(game_client)
    _set(game_client, [{"building": "mine-de-fer", "level": 1}])  # niveau déjà dépassé partout
    _run(game_client)
    builder = _bot(game_client).builder
    assert builder.needs_loop() is False and builder.next_due() is None


def test_a_transport_in_flight_gives_the_arrival_time_instead_of_the_timer(game_client, game):
    _scan(game_client)
    _set(game_client, [MINE_CONCORDE])
    game.set_pillars(planets={EGIDE: {"closed": True}})
    _bot(game_client).pillars.set_status({EGIDE: {"closed": True}})
    assert game_client.put("/api/transport", json={"enabled": True, "donors": [EGIDE], "method": "PILLARS", "models": ["Expe"],
                                                   "ships": [TESTO], "margin": 0}).status_code == 200
    _run(game_client)
    builder = _bot(game_client).builder
    arrival = _bot(game_client).transporter.arrival(CONCORDE)
    assert arrival is not None and 2234 + 30 - 5 <= arrival - time.time() <= 2234 + 300 + 1  # temps de vol lu + 30 s à 5 min
    assert builder.next_due() == arrival  # le prochain passage est à l'arrivée du transport
    assert builder.needs_loop() is False  # Concorde n'attend plus rien d'inconnu
    summary = _run(game_client)
    assert "1 planète(s) occupée(s)" in summary  # Concorde n'est pas visitée avant l'arrivée

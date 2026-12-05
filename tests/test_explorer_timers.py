"""Explorations : le bot lit l'heure de retour de chaque exploration en cours (« Missions en cours ») et repasse au plus proche retour."""

import time

CONCORDE, EGIDE, STRATE = "8-50-Concorde", "6-79-Egide", "9-169-Strate"
BASE = {"method": "PILLARS", "composition": "model", "model": "Expe", "units": {}, "copies": 1, "duration": 1,
        "planets": [CONCORDE], "per_planet": False}


def _bot(client):
    return client.app.state.bot


def _scan(client):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3


def _set(client, **patch):
    body = {**BASE, **patch}
    body["planets"] = [{"name": p, "copies": body["copies"]} if isinstance(p, str) else p for p in body["planets"]]
    assert client.put("/api/explorations", json=body).status_code == 200


def _run(client):
    return client.portal.call(_bot(client).explorer.run_pass)


def test_the_scheduler_returns_when_the_first_exploration_comes_back(game_client, game):
    _scan(game_client)
    game.set_exp(active=0, seconds=600)  # chaque exploration revient dans 10 min
    _set(game_client, copies=2)
    _run(game_client)
    explorer = _bot(game_client).explorer
    assert abs(explorer.next_due() - (time.time() + 600)) < 20
    assert explorer.needs_loop() is False  # les retours sont connus : le minuteur du joueur n'est pas nécessaire


def test_a_late_return_is_read_again_at_the_next_pass(game_client, game):
    _scan(game_client)
    game.set_exp(active=0, active_max=2, seconds=600)
    _set(game_client, copies=2)
    _run(game_client)
    game.set_exp(shift_missions=300)  # le jeu repousse le retour de 5 minutes
    result = _run(game_client)
    assert "plus de place pour une exploration active" in result  # rien n'est rentré : pas de lancement
    assert abs(_bot(game_client).explorer.next_due() - (time.time() + 900)) < 20  # la nouvelle heure affichée par le jeu
    assert _bot(game_client).explorer.needs_loop() is False


def test_unreadable_mission_cards_leave_the_players_timer(game_client, game):
    _scan(game_client)
    game.set_exp(active=0, seconds=600, hide_missions=True)  # le compteur monte mais aucune carte ne s'affiche
    _set(game_client)
    _run(game_client)
    explorer = _bot(game_client).explorer
    assert explorer.needs_loop() is True and explorer.next_due() is None


def test_a_skipped_planet_keeps_the_players_timer_as_a_check(game_client, game):
    _scan(game_client)
    game.set_exp(active=0, seconds=600)
    _set(game_client, planets=[STRATE, CONCORDE])  # Strate : aucune brèche proche, planète sautée
    assert "1 planète(s) sautée(s)" in _run(game_client)
    explorer = _bot(game_client).explorer
    assert explorer.next_due() is not None  # Concorde a lancé : on connaît son retour
    assert explorer.needs_loop() is True  # mais Strate attend autre chose qu'un retour


def test_the_daily_quota_is_not_freed_by_a_return(game_client, game):
    _scan(game_client)
    game.set_exp(active=0, daily=46, daily_max=46)
    _set(game_client)
    assert "quota quotidien atteint" in _run(game_client)
    assert _bot(game_client).explorer.needs_loop() is True


def test_an_interrupted_pass_never_trusts_the_returns(game_client, game):
    _scan(game_client)
    game.set_exp(active=0, seconds=600)
    _set(game_client)
    _bot(game_client)._manual = True
    assert "interrompu" in _run(game_client)
    assert _bot(game_client).explorer.needs_loop() is True

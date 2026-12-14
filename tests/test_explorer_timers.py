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


# ------------------------------------------------------------------ quota quotidien atteint (GRAZI-273)
def _quota_full(client, game):
    _scan(client)
    game.set_exp(active=0, daily=46, daily_max=46)
    _set(client)


def test_after_the_quota_one_safety_pass_then_no_more_game_visits_today(game_client, game):
    _quota_full(game_client, game)
    explorer = _bot(game_client).explorer
    assert "quota quotidien atteint (46/46)" in _run(game_client)  # constat
    assert explorer.quota_blocked() is False
    assert "quota quotidien atteint (46/46)" in _run(game_client)  # passage de sécurité : le jeu est relu
    assert explorer.quota_blocked() is True
    result = _run(game_client)  # plus aucune visite
    assert "plus aucune exploration aujourd'hui" in result
    assert [a for a in game.actions() if a["kind"] == "exploration"] == []


def test_a_blocked_quota_waits_for_tomorrow_without_the_players_timer(game_client, game):
    _quota_full(game_client, game)
    explorer = _bot(game_client).explorer
    _run(game_client)
    _run(game_client)
    assert explorer.needs_loop() is False
    assert 0 < explorer.next_due() - time.time() <= 24 * 3600 + 60  # minuit, heure française


def test_the_quota_block_ends_with_the_day(game_client, game):
    _quota_full(game_client, game)
    explorer = _bot(game_client).explorer
    _run(game_client)
    _run(game_client)
    assert explorer.quota_blocked() is True
    explorer._quota_day = "hier"  # le lendemain
    assert explorer.quota_blocked() is False
    game.set_exp(daily=0)  # le jeu a remis le compteur à zéro
    assert "1 lancement(s)" in _run(game_client)


def test_a_counter_below_the_quota_clears_the_safety_count(game_client, game):
    _quota_full(game_client, game)
    explorer = _bot(game_client).explorer
    _run(game_client)  # constat 1
    game.set_exp(daily=10)  # le jeu a rendu des places : le constat est oublié
    _run(game_client)
    game.set_exp(daily=46)
    _run(game_client)  # constat 1 de nouveau, pas 2
    assert explorer.quota_blocked() is False


def test_a_launch_that_fills_the_quota_counts_as_the_first_check(game_client, game):
    _scan(game_client)
    game.set_exp(active=0, daily=45, daily_max=46)
    _set(game_client)
    explorer = _bot(game_client).explorer
    assert "1 lancement(s)" in _run(game_client)  # le dernier lancement remplit le quota
    assert explorer.quota_blocked() is False
    _run(game_client)  # passage de sécurité
    assert explorer.quota_blocked() is True

"""Forages dans le faux jeu : planète minière la plus proche de la ressource voulue, places, phases, relance sur la même."""

EGIDE = "6-79-Egide"
BASE = {"planets": [EGIDE], "resources": ["fer"], "miners": 150000, "slots": 2, "delay_min": 0, "delay_max": 0}


def _bot(client):
    return client.app.state.bot


def _scan(client):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3


def _set(client, **patch):
    res = client.put("/api/minings", json={**BASE, **patch})
    assert res.status_code == 200, res.text


def _run(client):
    return client.portal.call(_bot(client).miner.run_pass)


def _sent(game):
    return [(a["target"], a["miners"]) for a in game.actions() if a["kind"] == "mining"]


def test_each_place_goes_to_the_nearest_free_mining_planet_of_the_resource(game_client, game):
    _scan(game_client)
    _set(game_client)
    summary = _run(game_client)
    assert summary.startswith("2 forage(s) lancé(s)"), summary
    assert _sent(game) == [("M68 18 22", 150000), ("M78 16 44", 150000)]  # le cristal (plus proche) n'est pas visé
    assert [t["phase"] for t in _bot(game_client).minings.tracked()] == ["aller", "aller"]
    assert "0 forage(s) lancé(s) ; 2 en cours" in _run(game_client) and len(_sent(game)) == 2


def test_a_target_lost_just_after_typing_is_typed_again(game_client, game):
    # Vrai jeu (08/11) : « cible M68 18 22 refusée par le jeu » alors que la même saisie à la main est acceptée.
    game.reset(wipe_target=1)
    _scan(game_client)
    _set(game_client, slots=1)
    summary = _run(game_client)
    assert summary.startswith("1 forage(s) lancé(s)"), summary
    assert _sent(game) == [("M68 18 22", 150000)]


def test_a_target_never_shown_is_explained_in_the_log(game_client, game):
    game.reset(wipe_target=5)
    _scan(game_client)
    _set(game_client, slots=1)
    assert _run(game_client).startswith("0 forage(s) lancé(s)") and _sent(game) == []
    logs = [e["msg"] for e in game_client.get("/api/status?limit=50").json()["logs"]]
    assert any("cible M68 18 22 refusée par le jeu (champ Cible" in line for line in logs), logs


def test_the_place_is_relaunched_on_the_same_mining_planet_after_the_return(game_client, game):
    _scan(game_client)
    _set(game_client, slots=1)
    _run(game_client)
    game.set_mine(active=[{"origin": EGIDE, "site": "M68 18 22", "phase": "extraction"}])
    _run(game_client)
    assert _bot(game_client).minings.tracked()[0]["phase"] == "extraction"
    game.set_mine(active=[{"origin": EGIDE, "site": "M68 18 22", "phase": "retour", "end_in": 300}])
    _run(game_client)
    assert _bot(game_client).minings.tracked()[0]["phase"] == "retour"
    game.set_mine(active=[])  # rentrée ; délai nul : relance tout de suite, sur la même planète minière
    _run(game_client)
    assert _sent(game) == [("M68 18 22", 150000), ("M68 18 22", 150000)]


def test_a_vanished_mining_planet_means_a_new_search(game_client, game):
    _scan(game_client)
    _set(game_client, slots=1)
    _run(game_client)
    game.set_mine(active=[], mines=[["M78 16 44", "fer", 11650, 1650]])  # M68 18 22 épuisée et disparue
    _run(game_client)
    assert _sent(game) == [("M68 18 22", 150000), ("M78 16 44", 150000)]


def test_a_forage_in_progress_after_a_restart_takes_its_place(game_client, game):
    _scan(game_client)
    game.set_mine(active=[{"origin": EGIDE, "site": "M68 18 22", "phase": "extraction"}])
    _set(game_client, slots=1)
    assert "0 forage(s) lancé(s) ; 1 en cours" in _run(game_client) and _sent(game) == []


def test_nothing_when_no_mining_planet_of_the_resource_exists(game_client, game):
    _scan(game_client)
    _set(game_client, resources=["ether"], slots=1)  # la seule planète d'Éther est près de Concorde, trop loin pour Egide
    game.set_mine(mines=[["M70 00 01", "cristal", 11600, 1500]])
    assert _run(game_client).startswith("0 forage(s) lancé(s)") and _sent(game) == []


def _drills(game):
    return [a.get("drill") for a in game.actions() if a["kind"] == "mining"]


def test_a_navette_drills_without_miners(game_client, game):
    # Code public du jeu (17/12/2026) : la Navette de forage part seule, sans Mineur.
    game.set_mine(drills={"foreuse": 5, "navette": 2})
    _scan(game_client)
    _set(game_client, drills=["navette"], slots=1)
    summary = _run(game_client)
    assert summary.startswith("1 forage(s) lancé(s)") and "Navette de forage" in summary, summary
    assert _sent(game) == [("M68 18 22", 0)] and _drills(game) == ["navette"]
    assert _bot(game_client).minings.tracked()[0]["drill"] == "navette"


def test_both_drills_foreuse_first_then_navette(game_client, game):
    game.set_mine(drills={"foreuse": 1, "navette": 1})
    _scan(game_client)
    _set(game_client, drills=["foreuse", "navette"], slots=2)
    summary = _run(game_client)
    assert summary.startswith("2 forage(s) lancé(s)"), summary
    assert _drills(game) == ["foreuse", "navette"] and _sent(game) == [("M68 18 22", 150000), ("M78 16 44", 0)]


def test_no_drill_on_the_planet_launches_nothing_and_says_why(game_client, game):
    game.set_mine(drills={"foreuse": 3, "navette": 0})
    _scan(game_client)
    _set(game_client, drills=["navette"], slots=1)
    assert _run(game_client).startswith("0 forage(s) lancé(s)") and _sent(game) == []
    logs = [e["msg"] for e in game_client.get("/api/status?limit=50").json()["logs"]]
    assert any("aucun engin de forage (Navette de forage) sur 6-79-Egide" in line for line in logs), logs


def _logs(client):
    return [e["msg"] for e in client.get("/api/status?limit=100").json()["logs"]]


def test_other_start_before_neighbor_zones(game_client, game):
    _scan(game_client)
    _set(game_client, planets=[EGIDE, "8-50-Concorde"], resources=["ether"], slots=1)
    summary = _run(game_client)
    assert _sent(game) == [("Z25 50 50", 150000)], summary
    assert _bot(game_client).minings.tracked()[0]["planet"] == "8-50-Concorde"
    assert _bot(game_client).minings.zone == 0
    assert any(EGIDE in msg and "locale" in msg for msg in _logs(game_client))


def test_resume_at_fifth_zone_and_keep_resource_filter(game_client, game):
    _scan(game_client)
    _set(game_client, slots=1)
    game.set_mine(mines=[["M70 00 01", "cristal", 17970, 1544], ["M68 18 22", "fer", 5170, 1544]])
    assert _run(game_client).startswith("0 forage") and not _sent(game)
    assert _bot(game_client).minings.zone == 4, _logs(game_client)
    summary = _run(game_client)
    assert _sent(game) == [("M68 18 22", 150000)], (summary, _logs(game_client))
    assert _bot(game_client).minings.zone == 5
    assert any("zone 5 " in msg for msg in _logs(game_client))


def test_incomplete_map_and_next_attempt_logged(game_client, game):
    _scan(game_client)
    _set(game_client, slots=1)
    game.set_exp(map_api=False)
    bot = _bot(game_client)
    assert game_client.put("/api/features/minings", json={"enabled": True}).is_success
    game_client.portal.call(bot.scheduler._run, bot.scheduler._features["minings"])
    logs = _logs(game_client)
    assert bot.minings.zone == 0 and not _sent(game)
    assert any("lecture incomplète" in msg for msg in logs), logs
    assert any("prochain essai prévu" in msg and "(Paris)" in msg for msg in logs), logs


def test_four_zone_limit_shared_by_all_starts_and_slots(game_client, game):
    _scan(game_client)
    _set(game_client, planets=[EGIDE, "8-50-Concorde"], slots=2)
    game.set_mine(mines=[["M68 18 22", "fer", 17970, 1544], ["M78 16 44", "fer", 5170, 1544]])
    summary = _run(game_client)
    assert _sent(game) == [("M68 18 22", 150000)], (summary, _logs(game_client))
    assert _bot(game_client).minings.zone == 4, _logs(game_client)


def test_partial_zone_does_not_block_spiral_and_is_retried(game_client, game):
    _scan(game_client)
    _set(game_client, slots=1, resources=["cristal"])
    game.set_exp(map_page_size=1, map_list_dead=True)
    game.set_mine(mines=[["M68 18 22", "fer", 17970, 1544], ["M70 00 01", "cristal", 17980, 1544]])
    assert _run(game_client).startswith("0 forage") and not _sent(game)
    assert _bot(game_client).minings.zone == 4, _logs(game_client)
    assert any("zone 1 " in msg and "incomplète" in msg for msg in _logs(game_client))
    game.set_exp(map_list_dead=False, map_page_size=None)
    summary = _run(game_client)
    assert _sent(game) == [("M70 00 01", 150000)], (summary, _logs(game_client))
    assert _bot(game_client).minings.zone == 4
    assert any("zone 1 " in msg and "reprise" in msg for msg in _logs(game_client))


def test_repeated_partial_list_still_allows_three_new_zones(game_client, game):
    _scan(game_client)
    _set(game_client, slots=1, resources=["cristal"])
    store = _bot(game_client).minings
    for index in range(4):
        store.record_zone(store.get(), EGIDE, index, partial=index < 2, retry=False)
    game.set_exp(map_page_size=1, map_list_dead=True)
    game.set_mine(mines=[["M68 18 22", "fer", 17970, 1544], ["M70 00 01", "cristal", 17980, 1544]])
    summary = _run(game_client)
    assert "recherche incomplète" in summary and not _sent(game), summary
    assert store.zone == 7 and store.pending_zones == [(EGIDE, 1), (EGIDE, 0)], _logs(game_client)
    zones = [line.split(" · zone ")[1].split()[0] for line in _logs(game_client) if " · zone " in line]
    assert zones == ["1", "5", "6", "7"]


def test_crystal_in_second_zone_after_incomplete_first_zone(game_client, game):
    _scan(game_client)
    _set(game_client, slots=1, resources=["cristal"], drills=["navette"])
    game.set_exp(map_page_size=1, map_list_dead=True)
    game.set_mine(drills={"foreuse": 0, "navette": 1}, mines=[
        ["M68 18 22", "fer", 17970, 1544], ["M78 16 44", "fer", 17980, 1544],
        ["M70 00 01", "cristal", 17970, 7944],
    ])
    summary = _run(game_client)
    assert _sent(game) == [("M70 00 01", 0)] and _drills(game) == ["navette"], (summary, _logs(game_client))
    store = _bot(game_client).minings
    assert store.zone == 2 and store.pending_zones == [(EGIDE, 0)]

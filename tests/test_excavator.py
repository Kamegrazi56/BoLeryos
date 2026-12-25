"""Fouilles dans le faux jeu : relevé des sites libres, lancements Fouille par Fouille (durée et équipe de chacune), Mira Venn,
délai avant relance, relance à l'identique."""

import pytest

from app.excavator import parse_rt

EGIDE, CONCORDE, STRATE = "6-79-Egide", "8-50-Concorde", "9-169-Strate"
TEAM = {"Scientifique": 2500, "Mineur": 2500}
BASE = {"duration": 6, "units": TEAM, "copies": 1, "fouilles": [], "planets": [{"name": EGIDE, "copies": 2}],
        "per_slot": False, "mira": EGIDE, "delay_min": 0, "delay_max": 0, "max_rt": None}


def _bot(client):
    return client.app.state.bot


def _scan(client):
    r = client.post("/api/planets/scan").json()
    assert len(r["planets"]) == 3


def _set(client, **patch):
    res = client.put("/api/excavations", json={**BASE, **patch})
    assert res.status_code == 200, res.text


def _run(client):
    return client.portal.call(_bot(client).excavator.run_pass)


def _launched(game):
    return [a for a in game.actions() if a["kind"] == "excavation"]


def _forbidden(game):
    return [a for a in game.actions() if a["kind"] == "forbidden"]


def test_the_daily_record_finds_the_nearest_free_slots(game_client, game):
    _scan(game_client)
    _set(game_client, planets=[{"name": EGIDE, "copies": 2}, {"name": CONCORDE, "copies": 2}, {"name": STRATE, "copies": 2}])
    daily = game_client.post("/api/excavations/scan").json()["daily"]
    assert [s["address"] for s in daily["sites"][EGIDE]] == ["M58 80 21", "M68 75 95"]
    assert daily["sites"][CONCORDE][0]["address"] == "Z25 70 30" and daily["sites"][CONCORDE][0]["source"] == "carte"
    assert STRATE in daily["error"] and daily["max_active"] == 6
    assert _launched(game) == []  # le relevé ne lance rien


def test_each_excavation_goes_to_the_nearest_free_site_and_mira_goes_with_the_first(game_client, game):
    _scan(game_client)
    _set(game_client)
    summary = _run(game_client)
    assert summary.startswith("2 Fouille(s) lancée(s)"), summary
    first, second = _launched(game)
    assert (first["planet"], first["target"], first["hours"], first["mira"]) == (EGIDE, "M58 80 21", 6, True)
    assert first["units"] == TEAM
    assert (second["target"], second["mira"]) == ("M68 75 95", False)  # Mira part avec la Fouille 1 seulement
    assert [(t["site"], t["slot"]) for t in _bot(game_client).excavations.tracked()] == [("M58 80 21", 0), ("M68 75 95", 1)]
    assert "2 Fouille(s) déjà en cours" in _run(game_client) and len(_launched(game)) == 2  # tout est parti : rien de plus
    assert _forbidden(game) == []


def test_each_excavation_has_its_own_duration_and_team_and_is_relaunched_identically(game_client, game):
    _scan(game_client)
    small = {"Mineur": 1000}
    _set(game_client, per_slot=True, mira="",
         planets=[{"name": EGIDE, "copies": 2, "fouilles": [{"duration": 6, "units": TEAM}, {"duration": 24, "units": small}]}])
    _run(game_client)
    assert [(a["target"], a["hours"], a["units"]) for a in _launched(game)] == [("M58 80 21", 6, TEAM), ("M68 75 95", 24, small)]
    game.set_exc(active=[{"origin": EGIDE, "site": "M58 80 21", "hours": 6, "end_in": 3000}])  # la Fouille 2 (24 h) est finie
    _run(game_client)
    relaunched = _launched(game)[-1]
    assert (len(_launched(game)), relaunched["hours"], relaunched["units"]) == (3, 24, small)  # même durée, même équipe


def test_a_finished_excavation_is_relaunched_after_the_delay(game_client, game):
    _scan(game_client)
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}], mira="")
    _run(game_client)
    game.set_exc(active=[])  # la Fouille est terminée dans le jeu
    _run(game_client)
    assert [a["target"] for a in _launched(game)] == ["M58 80 21", "M58 80 21"]  # délai nul : relancée tout de suite


def test_the_place_waits_for_the_delay_chosen_by_the_player(game_client, game):
    _scan(game_client)
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}], mira="", delay_min=30, delay_max=60)
    _run(game_client)
    game.set_exc(active=[])
    assert "1 Fouille(s) déjà en cours" in _run(game_client) and len(_launched(game)) == 1
    tracked = _bot(game_client).excavations.tracked()
    assert len(tracked) == 1 and 30 * 60 <= tracked[0]["ready"] - tracked[0]["end"] <= 60 * 60


def test_an_excavation_running_in_the_game_takes_a_place_and_its_site(game_client, game):
    _scan(game_client)
    game.set_exc(active=[{"origin": EGIDE, "site": "M58 80 21", "hours": 6, "end_in": 3000}])  # lancée à la main
    _set(game_client, mira="", sync=False)  # « Relancer ensemble » : voir test_excavation_sync (la place attendrait le départ groupé)
    _run(game_client)
    assert [a["target"] for a in _launched(game)] == ["M68 75 95"]  # une seule place libre, et pas sur le site déjà fouillé


def test_a_planet_chosen_after_the_daily_record_gets_its_sites_at_the_next_pass(game_client, game):
    _scan(game_client)
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}], mira="")
    _run(game_client)  # relevé du jour : Egide seule
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}, {"name": CONCORDE, "copies": 1}], mira="")
    _run(game_client)
    assert _bot(game_client).excavations.daily()["sites"][CONCORDE][0]["address"] == "Z25 70 30"
    assert [a["planet"] for a in _launched(game)] == [EGIDE, CONCORDE]


def test_nothing_is_launched_when_the_game_has_no_free_excavation(game_client, game):
    _scan(game_client)
    game.set_exc(max=1, active=[{"origin": CONCORDE, "site": "Z25 70 30", "hours": 3, "end_in": 3000}])
    _set(game_client)
    summary = _run(game_client)
    assert "toutes les Fouilles possibles sont en cours (1/1)" in summary and _launched(game) == []


def test_mira_busy_means_leaving_without_a_hero(game_client, game):
    _scan(game_client)
    game.set_exc(mira_busy=True)
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}])
    _run(game_client)
    assert [a["mira"] for a in _launched(game)] == [False]


def test_nothing_is_launched_without_a_team(game_client, game):
    assert "rien à lancer" in _run(game_client)  # réglages par défaut : pas d'équipe
    assert game.actions() == []


def test_two_unconfirmed_launches_stop_the_feature(game_client, game):
    _scan(game_client)
    game.set_exc(no_effect=True)  # le clic ne fait rien de visible
    _set(game_client)
    summary = _run(game_client)
    assert "désactivée après deux lancements non confirmés" in summary and _launched(game) == []


def test_free_slots_on_the_next_pages_of_the_map_list_are_found(game_client, game):
    """Vrai jeu (Asterion, 2026-11-22) : 25 objets par réponse, les emplacements libres sont en dernier → il faut descendre la liste."""
    _scan(game_client)
    game.set_exp(map_page_size=1)
    _set(game_client)
    daily = game_client.post("/api/excavations/scan").json()["daily"]
    assert [s["address"] for s in daily["sites"][EGIDE]] == ["M58 80 21", "M68 75 95"]
    assert daily["sites"][EGIDE][0]["source"] == "carte"
    view = _bot(game_client).excavator.map_view
    assert view["pages"] > 1 and view["free_read"] == 2 and view["free_announced"] == 2 and not view["truncated"]


def test_fouilles_keep_page_received_before_scroll(game_client, game, monkeypatch) -> None:
    """La carte a déjà chargé la deuxième page avant que le bot commence à lire la liste."""
    _scan(game_client)
    game.set_exp(map_page_size=1)
    _set(game_client, planets=[{"name": EGIDE, "copies": 1}])
    excavator = _bot(game_client).excavator
    more = excavator._more_objects

    async def prefetch(projection: dict, portions: list) -> list:
        async with excavator.page.expect_response("**/map/continuous/list/page") as response:
            await excavator._scroll_list()
        await (await response.value).json()
        return await more(projection, portions)

    monkeypatch.setattr(excavator, "_more_objects", prefetch)
    daily = game_client.post("/api/excavations/scan").json()["daily"]
    view = excavator.map_view
    assert view["objects"] == view["total"]
    assert view["free_read"] == 2 and not view["truncated"]
    assert [s["address"] for s in daily["sites"][EGIDE]] == ["M58 80 21", "M68 75 95"]
    assert not _launched(game)


def test_fouilles_retry_a_missed_scroll_on_the_same_map(game_client, game, monkeypatch) -> None:
    _scan(game_client)
    game.set_exp(map_page_size=1)
    _set(game_client, duration=3, mira="", planets=[{"name": EGIDE, "copies": 1}])
    _bot(game_client).excavations.set_daily({}, 6, "test", tried=[EGIDE])
    excavator = _bot(game_client).excavator
    scroll = excavator._scroll_list
    attempts = []

    async def miss_first_scroll() -> None:
        attempts.append(excavator.map_view)
        if len(attempts) > 1:
            await scroll()

    monkeypatch.setattr(excavator, "_scroll_list", miss_first_scroll)
    _run(game_client)
    daily = _bot(game_client).excavations.daily()
    assert attempts[0] is attempts[1]
    assert [s["address"] for s in daily["sites"][EGIDE]] == ["M58 80 21", "M68 75 95"]
    assert not excavator.map_view["truncated"]
    assert len(_launched(game)) == 1
    _run(game_client)
    assert [(a["target"], a["hours"]) for a in _launched(game)] == [("M58 80 21", 3)]
    assert not _forbidden(game)


def test_an_unreadable_list_is_reported_instead_of_claiming_there_is_no_free_site(game_client, game):
    _scan(game_client)
    game.set_exp(map_page_size=1, map_list_dead=True)
    _set(game_client, planets=[{"name": STRATE, "copies": 1}], mira=STRATE)
    daily = game_client.post("/api/excavations/scan").json()["daily"]
    assert "planète(s) libre(s)" in daily["error"] or "aucun emplacement libre" in daily["error"]
    assert "objet(s) lu(s)" in daily["error"]
    assert _launched(game) == []


def test_free_sites_are_scanned_again_before_each_launch(game_client, game):
    """Demande du joueur (GRAZI-53) : le relevé du jour peut être périmé ; le bot relève les positions libres avant chaque lancement."""
    _scan(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 2}])
    stale = [{"address": "A00 00 00", "distance": 1.0, "source": "carte"}]  # site qui n'existe plus sur la carte
    _bot(game_client).excavations.set_daily({EGIDE: stale}, 6, "test", tried=[EGIDE])
    summary = _run(game_client)
    assert [a["target"] for a in _launched(game)] == ["M58 80 21", "M68 75 95"], summary
    assert [s["address"] for s in _bot(game_client).excavations.daily()["sites"][EGIDE]][:1] == ["M58 80 21"]


def test_more_excavations_than_free_sites_go_planet_by_planet_until_the_game_is_full(game_client, game):
    """Demande du joueur (2026-11-22) : chaque planète lance autant de Fouilles que de sites trouvés, une planète sans site est
    sautée, et le bot s'arrête quand le jeu est plein."""
    _scan(game_client)
    game.set_exc(max=3)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 3}, {"name": STRATE, "copies": 3}, {"name": CONCORDE, "copies": 3}])
    summary = _run(game_client)
    assert [(a["planet"], a["target"]) for a in _launched(game)] == [(EGIDE, "M58 80 21"), (EGIDE, "M68 75 95"), (CONCORDE, "Z25 70 30")], summary
    assert "toutes les Fouilles possibles sont en cours (3/3)" in summary
    assert _forbidden(game) == []


@pytest.mark.parametrize("raw,expected", [("0,077 RT", 0.077), ("0,077\u00a0RT", 0.077), ("1 234,5 RT", 1234.5), ("1\u202f234 RT", 1234.0),
                                           ("1.234,5", 1234.5), ("56", 56.0), ("12.5", 12.5), (" 7 ", 7.0), ("500 rt", 500.0),
                                           ("—", None), ("", None), ("beaucoup", None), ("1 2 x", None), ("1.234", None), ("RT", None)])
def test_the_rt_cost_is_read_or_left_unknown(raw, expected):
    assert parse_rt(raw) == expected


def test_an_excavation_costing_more_rt_than_the_maximum_is_not_launched(game_client, game):
    _scan(game_client)
    game.set_exc(rt_rate=0.1)  # équipe de 5 000 unités : « 500 RT »
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}], max_rt=499.9)
    summary = _run(game_client)
    assert _launched(game) == [] and "0 Fouille(s) lancée(s)" in summary
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}], max_rt=500)
    assert len(_launched(game)) == 0 and _run(game_client).startswith("1 Fouille(s) lancée(s)")


def test_without_a_maximum_the_rt_cost_is_not_looked_at(game_client, game):
    _scan(game_client)
    game.set_exc(rt_rate=1000)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}])
    assert _run(game_client).startswith("1 Fouille(s) lancée(s)")


def test_a_fractional_rt_cost_is_compared_without_rounding(game_client, game):
    _scan(game_client)
    game.set_exc(rt_rate=0.0000154)  # équipe de 5 000 unités : « 0,077 RT », comme sur le vrai jeu
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}], max_rt=0.07)
    assert _launched(game) == [] and "0 Fouille(s) lancée(s)" in _run(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}], max_rt=0.08)
    assert _run(game_client).startswith("1 Fouille(s) lancée(s)")


def test_the_next_pass_is_at_the_earliest_return_so_a_shorter_mira_excavation_is_not_held_by_the_others(game_client):
    """GRAZI-139 : la Fouille de Mira Venn (plus courte) finit avant les autres ; chaque Fouille garde sa propre heure."""
    import time as _time

    excavator = game_client.app.state.bot.excavator
    now = _time.time()
    excavator.store.set_tracked([
        {"planet": "6-79-Egide", "slot": 0, "duration": 24, "site": "M58 80 21", "end": now + 7200, "ready": now + 7300},
        {"planet": "6-79-Egide", "slot": 1, "duration": 3, "site": "M68 75 95", "end": now + 1800, "ready": now + 1900},  # avec Mira
    ])
    assert excavator.next_due() == now + 1900


def _sleep_planning(client, on: bool = True) -> None:
    """Planning dont la plage en cours se termine dans 1 h et dont la suivante commence dans 23 h : le réveil est à 23 h d'ici."""
    from datetime import datetime, timedelta

    from app.planning import TIMEZONE

    now = datetime.now(TIMEZONE)
    slot = [{"start": f"{now - timedelta(hours=1):%H:%M}", "end": f"{now + timedelta(hours=1):%H:%M}"}]
    days = {d: slot for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
    res = client.put("/api/planning", json={"enabled": on, "days": days, "offset_min": 0, "offset_max": 0})
    assert res.status_code == 200, res.text


def test_the_last_excavation_before_the_pause_gets_the_duration_closest_to_the_wake_up(game_client, game):
    """GRAZI-150 : réglée sur 6 h, la Fouille qui finirait dans la pause part sur 24 h (réveil dans 23 h) quand la case est cochée."""
    _scan(game_client)
    _sleep_planning(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}], long_sleep=True)
    assert _run(game_client).startswith("1 Fouille(s) lancée(s)")
    assert [a["hours"] for a in _launched(game)] == [24]
    assert [t["duration"] for t in _bot(game_client).excavations.tracked()] == [24]


@pytest.mark.parametrize("long_sleep,planning_on,ignores", [(False, True, False), (True, False, False), (True, True, True)])
def test_the_duration_stays_as_set_without_the_option_without_a_planning_or_outside_the_planning(game_client, game, long_sleep, planning_on, ignores):
    _scan(game_client)
    _sleep_planning(game_client, planning_on)
    _bot(game_client).scheduler.update("excavations", {"enabled": True, "ignore_planning": ignores})
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}], long_sleep=long_sleep)
    assert _run(game_client).startswith("1 Fouille(s) lancée(s)")
    assert [a["hours"] for a in _launched(game)] == [6]


def test_a_long_excavation_too_expensive_in_rt_falls_back_to_the_set_duration(game_client, game):
    _scan(game_client)
    _sleep_planning(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}], long_sleep=True)
    excavator, real = _bot(game_client).excavator, _bot(game_client).excavator._within_rt_budget

    async def budget(planet):  # le jeu affiche un coût au-dessus du plafond pour toute durée autre que 6 h
        if (await excavator.page.locator("main").get_by_role("button", name="6 heures", exact=True).first.get_attribute("aria-pressed")) != "true":
            excavator._over_budget = True
            return False
        return await real(planet)

    excavator._within_rt_budget = budget
    assert _run(game_client).startswith("1 Fouille(s) lancée(s)")
    assert [a["hours"] for a in _launched(game)] == [6]

"""Recyclage des ruines dans le faux jeu : pop-up lu avant d'être fermé, recherche par secteurs, planète la plus proche,
nombre / « Max » / Recycleur I ou II, arrivée avant l'expiration, bouton manuel et commande Discord."""

import time

import pytest

from app import interruptions, ruin_pages
from tests.test_discord import _runner

CONCORDE, EGIDE, STRATE = "8-50-Concorde", "6-79-Egide", "9-169-Strate"
RUIN_A, RUIN_B = "A05 10 20", "B07 11 11"  # secteurs A et B : la recherche s'arrête vite quand le nombre attendu est connu


@pytest.fixture(autouse=True)
def fast_lists(monkeypatch):
    monkeypatch.setattr(ruin_pages, "LIST_POLL_SECONDS", 0.03)


def _bot(client):
    return client.app.state.bot


def _scan_planets(client):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3


def _enable(client):
    assert client.put("/api/features/ruins", json={"enabled": True}).status_code == 200


def _set(client, **settings):
    res = client.put("/api/ruins", json=settings)
    assert res.status_code == 200, res.text


def _event(game, ruins=None, recyclers=None, travel=None, **more):
    ruins = ruins if ruins is not None else [{"address": RUIN_A, "expire_in": 3000, "maximum": 4}]
    game.set_ruins(ruins=ruins, recyclers=recyclers or {EGIDE: {"Recycleur I": 6}},
                   recycle_travel=travel or {EGIDE: {r["address"]: 600 for r in ruins}}, **more)


def _wave(client, count=None):
    """Vague signalée puis passage complet, comme le fait l'ordonnanceur."""
    _bot(client).ruiner.signal("test", count)
    return client.portal.call(_bot(client).ruiner.run_pass)


def _filters(client) -> dict:
    """Cases cochées du menu « Filtres » du faux jeu (nom → cochée)."""
    return client.portal.call(_bot(client)._page.evaluate, "() => ruinFilters()")


def _sent(game):
    return [(a["planet"], a["address"], a["unit"], a["count"]) for a in game.actions() if a["kind"] == "recycle"]


def _forbidden(game):
    return [a for a in game.actions() if a["kind"] == "forbidden"]


# ------------------------------------------------------------------ recherche des ruines
def test_the_scan_finds_every_ruin_with_only_the_ruins_filter_and_gives_the_filters_back(game_client, game):
    _event(game, ruins=[{"address": RUIN_A, "expire_in": 3000}, {"address": "A45 66 12", "expire_in": 3000}, {"address": RUIN_B, "expire_in": 3000}])
    found = game_client.portal.call(_bot(game_client).ruiner.scan_ruins, 3)
    assert sorted(found) == ["A05 10 20", "A45 66 12", "B07 11 11"]
    filters = _filters(game_client)
    assert len(filters) == 19 and all(filters.values())  # le joueur retrouve tous ses filtres


def test_the_scan_keeps_the_filters_the_player_had(game_client, game):
    _event(game)
    ruiner = _bot(game_client).ruiner
    game_client.portal.call(ruiner.scan_ruins, 1)  # première visite : ouvre la Galaxie
    wanted = ["Planètes de joueurs", "Ruines"]
    game_client.portal.call(ruiner._filters, wanted)  # le joueur ne voulait que ces deux-là
    assert [n for n, on in _filters(game_client).items() if on] == wanted
    assert game_client.portal.call(ruiner.scan_ruins, 1) == [RUIN_A]
    assert [n for n, on in _filters(game_client).items() if on] == wanted


# ------------------------------------------------------------------ une vague
def test_a_wave_sends_the_wanted_recyclers_from_the_only_planet_that_has_them(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _set(game_client, count=4)
    _event(game)
    assert _wave(game_client, 1) == "1 ruine(s) recyclée(s) (4 recycleur(s)), 0 non traitée(s)"
    assert _sent(game) == [(EGIDE, RUIN_A, "Recycleur I", 4)] and _forbidden(game) == []
    state = _bot(game_client).ruins.state()
    assert state["pending"] is None and state["last_wave"]["launched"] == 1 and state["last_wave"]["recyclers"] == 4


def test_each_ruin_gets_the_nearest_planet_that_arrives_in_time(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _set(game_client, count=4, margin_s=60)
    ruins = [{"address": RUIN_A, "expire_in": 2500, "maximum": 4}, {"address": RUIN_B, "expire_in": 3000, "maximum": 4}]
    _event(game, ruins=ruins, recyclers={CONCORDE: {"Recycleur I": 6}, EGIDE: {"Recycleur I": 6}, STRATE: {}},
           travel={CONCORDE: {RUIN_A: 3000, RUIN_B: 500}, EGIDE: {RUIN_A: 1200, RUIN_B: 2000}})
    assert _wave(game_client, 2).startswith("2 ruine(s) recyclée(s) (8 recycleur(s))")
    assert sorted(_sent(game)) == [(EGIDE, RUIN_A, "Recycleur I", 4), (CONCORDE, RUIN_B, "Recycleur I", 4)]


def test_a_ruin_that_expires_before_the_fleet_arrives_is_left_alone_and_said(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _event(game, ruins=[{"address": RUIN_A, "expire_in": 500, "maximum": 4}], travel={EGIDE: {RUIN_A: 1800}})
    assert _wave(game_client, 1).startswith("0 ruine(s) recyclée(s) (0 recycleur(s)), 1 non traitée(s)")
    assert _sent(game) == []
    logs = [e["msg"] for e in game_client.get("/api/status?limit=50").json()["logs"]]
    assert any(RUIN_A in line and "expiration" in line for line in logs), logs


def test_the_number_is_capped_by_the_maximum_of_the_ruin_and_the_stock(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _set(game_client, count=10)
    _event(game, ruins=[{"address": RUIN_A, "expire_in": 3000, "maximum": 4}], recyclers={EGIDE: {"Recycleur I": 6}})
    _wave(game_client, 1)
    assert _sent(game) == [(EGIDE, RUIN_A, "Recycleur I", 4)]  # « Maximum : 4 recycleurs » de la ruine
    game.reset()
    _bot(game_client).ruins.set_state(handled={})  # une ruine traitée il y a moins de 3 h n'est pas reprise : on repart de zéro
    _event(game, ruins=[{"address": RUIN_A, "expire_in": 3000, "maximum": 99}], recyclers={EGIDE: {"Recycleur I": 3}})
    _wave(game_client, 1)
    assert _sent(game) == [(EGIDE, RUIN_A, "Recycleur I", 3)]  # il n'y en a que 3


def test_max_uses_the_games_max_button(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _set(game_client, mode="max")
    _event(game, ruins=[{"address": RUIN_A, "expire_in": 3000, "maximum": 99}], recyclers={EGIDE: {"Recycleur I": 6}})
    _wave(game_client, 1)
    assert _sent(game) == [(EGIDE, RUIN_A, "Recycleur I", 6)]  # tout le stock, par le bouton « Max »


def test_recycleur_ii_is_used_when_chosen_and_recycleur_i_is_never_touched(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _set(game_client, unit="II", count=2)
    _event(game, recyclers={EGIDE: {"Recycleur I": 6, "Recycleur II": 5}})
    _wave(game_client, 1)
    assert _sent(game) == [(EGIDE, RUIN_A, "Recycleur II", 2)]


def test_no_recycler_of_the_chosen_kind_means_nothing_is_sent(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _set(game_client, unit="II")
    _event(game, recyclers={EGIDE: {"Recycleur I": 6}})
    assert _wave(game_client, 1).startswith("0 ruine(s) recyclée(s)") and _sent(game) == []


def test_a_launch_blocked_by_the_game_is_retried_once_then_reported(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _event(game, recycle_blocked=True)
    assert _wave(game_client, 1).startswith("1 ruine(s) à reprendre")  # un échec technique est repris une fois
    assert _bot(game_client).ruins.state()["pending"] is not None
    assert _bot(game_client).ruiner.next_due() is not None
    summary = game_client.portal.call(_bot(game_client).ruiner.run_pass)
    assert summary.startswith("0 ruine(s) recyclée(s)") and _sent(game) == [] and _bot(game_client).ruins.state()["pending"] is None


def test_without_any_ruin_found_the_wave_is_searched_again_then_dropped(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _event(game, ruins=[])
    ruiner = _bot(game_client).ruiner
    assert "essai 1/3" in _wave(game_client)
    assert "essai 2/3" in game_client.portal.call(ruiner.run_pass) and ruiner.next_due() is not None
    assert game_client.portal.call(ruiner.run_pass) == "aucune ruine trouvée, vague abandonnée"
    assert _bot(game_client).ruins.state()["pending"] is None and _sent(game) == []


def test_an_old_wave_is_dropped_without_touching_the_game(game_client, game):
    _enable(game_client)
    _bot(game_client).ruins.signal_wave("test", None, now=time.time() - 3 * 3600)
    assert game_client.portal.call(_bot(game_client).ruiner.run_pass).startswith("vague trop ancienne")
    assert _bot(game_client).ruins.state()["pending"] is None and game.actions() == []


# ------------------------------------------------------------------ signal : pop-up, bouton, Discord
def _show_popup(client, game):
    """Le faux jeu affiche le pop-up « Nouvelle vague détectée » (page rechargée) ; la veille du bot tourne toute seule."""
    game.set_ruins(wave_popup={"count": 12})
    client.portal.call(_bot(client)._page.reload)


def _wait_for(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.2)
    return False


def test_the_wave_popup_is_read_then_closed_when_the_feature_is_on(game_client, game):
    _enable(game_client)
    _show_popup(game_client, game)
    assert _wait_for(lambda: _bot(game_client).ruins.state()["pending"] is not None)
    pending = _bot(game_client).ruins.state()["pending"]
    assert pending["source"] == "pop-up" and pending["count"] == 12
    assert _wait_for(lambda: any(a["kind"] == "wave_popup_closed" for a in game.actions()))  # lu d'abord, fermé ensuite


def test_the_wave_popup_is_left_alone_when_the_feature_is_off(game_client, game):
    _show_popup(game_client, game)
    time.sleep(3.0)  # la veille du bot passe plusieurs fois
    page = _bot(game_client)._page
    assert game_client.portal.call(page.evaluate, "() => !!document.querySelector('[aria-label*=\"Nouvelle vague\"]')")  # elle reste
    assert _bot(game_client).ruins.state()["pending"] is None and not any(a["kind"] == "wave_popup_closed" for a in game.actions())


def test_the_manual_button_is_refused_while_the_feature_is_off_and_works_once_on(game_client, game):
    res = game_client.post("/api/ruins/trigger").json()
    assert "désactivé" in res["message"] and res["pending"] is None
    _enable(game_client)
    res = game_client.post("/api/ruins/trigger").json()
    assert res["pending"]["source"] == "bouton" and "Vague signalée" in res["message"] and "OFF" in res["message"]
    assert "déjà signalée" in game_client.post("/api/ruins/trigger").json()["message"]  # double clic : même vague


def test_the_discord_wave_command_does_the_same(settings, tmp_path):
    manager, runner = _runner(settings, tmp_path)
    bot = manager.resolve()
    import asyncio

    def say():
        return asyncio.run(runner.execute(("vague", ""), {})).text

    assert "désactivé" in say()
    bot.scheduler.update("ruins", {"enabled": True})
    assert "Vague signalée" in say() and bot.ruins.state()["pending"]["source"] == "Discord"


def test_a_wave_signalled_to_an_enabled_feature_goes_before_the_other_features(game_client, game):
    api = game_client
    assert api.put("/api/features/constructions", json={"enabled": True, "min_minutes": 1, "max_minutes": 2}).status_code == 200
    _enable(api)
    scheduler = _bot(api).scheduler
    scheduler._runtime["constructions"].next_at = scheduler._runtime["ruins"].next_at = scheduler._clock() - 1
    assert scheduler._due().id == "ruins"  # même à l'arrière de la liste des priorités


# ------------------------------------------------------------------ règles et réglages
def test_the_event_rules_are_read_on_the_missions_page(game_client, game):
    _event(game, ruins_rules={"per_wave": 12, "cadence": "240–300 min", "ceiling": 40, "display": "30–40 min"})
    res = game_client.post("/api/ruins/rules").json()
    assert res["message"] == "Règles de l'événement relues." and res["rules"]["cadence_min"] == 240 and res["rules"]["ceiling"] == 40


def test_the_settings_api_validates_and_keeps_what_it_is_given(game_client):
    body = game_client.get("/api/ruins").json()
    assert body["settings"]["unit"] == "I" and body["enabled"] is False and body["pending"] is None
    assert game_client.put("/api/ruins", json={"unit": "III"}).status_code == 422
    assert game_client.put("/api/ruins", json={"cadence_min": 300, "cadence_max": 200}).status_code == 422
    done = game_client.put("/api/ruins", json={"unit": "II", "mode": "max", "cadence_auto": False, "cadence_min": 240, "cadence_max": 300}).json()
    assert done["settings"]["unit"] == "II" and done["settings"]["cadence_min"] == 240
    assert game_client.put("/api/ruins", json={"cadence_min": 0, "cadence_max": 0}).json()["settings"]["cadence_min"] is None


# ------------------------------------------------------------------ vérifications dans la fenêtre de la prochaine vague
def _known_rules(client, last_wave_ago_min=None):
    """Règles déjà lues aujourd'hui (le passage ne rouvre pas la page Missions) et, si on le veut, une dernière vague connue."""
    from app.planning import local_date

    values = {"rules": {"cadence_min": 180, "cadence_max": 260}, "rules_day": local_date()}
    if last_wave_ago_min is not None:
        values["last_wave_at"] = time.time() - last_wave_ago_min * 60
    _bot(client).ruins.set_state(**values)


def _idle(client):
    return client.portal.call(_bot(client).ruiner.run_pass)


def test_outside_the_window_of_the_next_wave_the_bot_sleeps_and_does_not_touch_the_game(game_client, game):
    _enable(game_client)
    _event(game)
    _known_rules(game_client, last_wave_ago_min=10)
    assert _idle(game_client).startswith("hors de la fenêtre de la prochaine vague, prochaine vérification à ")
    due = _bot(game_client).ruiner.next_due()
    assert 169 * 60 <= due - time.time() <= 171 * 60  # il se réveille au début de la fenêtre, pas toutes les heures
    assert game.actions() == [] and _bot(game_client).ruins.state()["pending"] is None
    assert game_client.get("/api/ruins").json()["next_check"] == due


def test_with_an_unknown_last_wave_the_bot_checks_at_the_chosen_rhythm_until_a_wave_appears(game_client, game):
    _enable(game_client)
    _set(game_client, check_every=12)
    _event(game, ruins=[])
    _known_rules(game_client)
    assert _idle(game_client).startswith("vérification : aucune nouvelle ruine, prochaine à ")
    assert 11 * 60 <= _bot(game_client).ruiner.next_due() - time.time() <= 12 * 60  # toutes les 12 minutes, selon le réglage
    assert _bot(game_client).ruins.state()["last_wave_at"] is None


def test_inside_the_window_new_ruins_are_a_wave_even_without_the_popup_and_are_recycled_once(game_client, game):
    _scan_planets(game_client)
    _enable(game_client)
    _set(game_client, count=4)
    _event(game)
    _known_rules(game_client, last_wave_ago_min=200)  # dans la fenêtre 180–260 min
    assert _idle(game_client).startswith("1 ruine(s) recyclée(s) (4 recycleur(s))")
    assert _sent(game) == [(EGIDE, RUIN_A, "Recycleur I", 4)]
    state = _bot(game_client).ruins.state()
    assert state["pending"] is None and state["last_wave_at"] > time.time() - 600  # la fenêtre repart de cette vague
    assert 179 * 60 <= _bot(game_client).ruiner.next_due() - time.time() <= 181 * 60
    _bot(game_client).ruins.set_state(last_wave_at=time.time() - 200 * 60)  # on se replace dans la fenêtre : la ruine est toujours là
    assert _idle(game_client).startswith("vérification : aucune nouvelle ruine")  # déjà traitée : pas relancée
    assert len(_sent(game)) == 1


def test_a_window_that_passed_without_a_wave_is_said_and_checking_goes_on(game_client, game):
    _enable(game_client)
    _event(game, ruins=[])
    _known_rules(game_client, last_wave_ago_min=400)
    assert "vague manquée ?" in _idle(game_client) and _bot(game_client).ruiner.next_due() - time.time() <= 10 * 60


def test_a_missing_event_page_pauses_the_searches_and_it_is_read_again_later(game_client, game):
    _enable(game_client)
    _known_rules(game_client)  # règles déjà lues aujourd'hui : la page Missions n'est pas rouverte
    _bot(game_client).ruins.set_state(event_over_until=time.time() + 3600)  # la page de l'événement manquait à la dernière lecture
    result = _idle(game_client)
    assert result.startswith("événement introuvable (terminé ?), pas de recherche") and game.actions() == []
    assert 59 * 60 <= _bot(game_client).ruiner.next_due() - time.time() <= 61 * 60

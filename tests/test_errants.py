"""Scan des Errants : lecture des textes, classement, heure du jour, puis scan complet dans le faux jeu (secteurs, pagination,
consultation expirée, arrêt, scan planifié)."""

import asyncio
import time
from datetime import datetime

import pytest

from app import errant_calibration, errant_scan, errants, ruin_pages
from app.errant_geo import units
from app.errants import ErrantError, ErrantStore, add_row, parse_name, parse_planet_line, parse_points, parse_row, ranked, validate
from app.planning import TIMEZONE

SCAN_SECONDS = 120


# ------------------------------------------------------------------ lecture des textes
def test_the_name_is_read_without_the_errant_tag():
    assert parse_name("Dorn-Forge-152 [AI]") == "Dorn-Forge-152"
    assert parse_name("  Harngar   [AI] ") == "Harngar"
    assert parse_name("Samzzz [P]") == "" and parse_name("Bpython") == "" and parse_name("") == ""


def test_the_planet_line_gives_the_planet_and_its_position():
    assert parse_planet_line("Dorn-Forge-152 7 · I27 62 39") == ("Dorn-Forge-152 7", "I27 62 39")
    assert parse_planet_line("Aeryn-Vortex Prime · I30 87 46") == ("Aeryn-Vortex Prime", "I30 87 46")
    assert parse_planet_line("Planete miniere I27 40 68") is None and parse_planet_line("") is None


@pytest.mark.parametrize("raw,value", [("981 686 996", 981686996), ("981 686 996", 981686996), ("981 686 996", 981686996),
                                       ("770674908", 770674908), ("?", None), ("", None), (None, None)])
def test_points_are_read_whatever_the_thousands_separator(raw, value):
    assert parse_points(raw) == value


def test_a_row_needs_an_errant_name_and_a_position_and_keeps_only_known_factions():
    row = parse_row("Dorn-Forge-152 [AI]", "Dorn-Forge-152 7 · I27 62 39", "haldens")
    assert row == {"name": "Dorn-Forge-152", "planet": "Dorn-Forge-152 7", "address": "I27 62 39", "faction": "haldens"}
    assert parse_row("Dorn-Forge-152 [AI]", "Dorn-Forge-152 7 · I27 62 39", "pirates")["faction"] == ""
    assert parse_row("Samzzz [P]", "Colonie 10 · I24 91 53", "") is None and parse_row("X [AI]", "sans adresse", "") is None


# ------------------------------------------------------------------ classement
def _entry(name, points, *addresses, faction="noctes"):
    return {"name": name, "faction": faction, "points": points,
            "planets": [{"planet": f"{name} {i}", "address": a} for i, a in enumerate(addresses, start=1)]}


def test_the_ranking_goes_by_points_then_name_with_unknown_points_last():
    out = ranked([_entry("Zed", 100, "A01 01 01"), _entry("Bob", None, "A01 01 02"), _entry("Ann", 100, "A01 01 03"), _entry("Top", 900, "A01 01 04")])
    assert [(e["rank"], e["name"]) for e in out] == [(1, "Top"), (2, "Ann"), (3, "Zed"), (4, "Bob")]


def test_an_errant_with_several_planets_lists_all_its_positions_once_each():
    found: dict = {}
    for planet, address in (("Kairo 7", "M69 34 68"), ("Kairo 2", "B05 10 20"), ("Kairo 7", "M69 34 68")):
        add_row(found, {"name": "Kairo", "planet": planet, "address": address, "faction": ""})
    add_row(found, {"name": "Kairo", "planet": "Kairo 3", "address": "C01 01 01", "faction": "veyrs"})
    assert list(found) == ["Kairo"] and found["Kairo"]["faction"] == "veyrs"  # la faction manquante est complétée
    assert [p["address"] for p in ranked(list(found.values()))[0]["planets"]] == ["B05 10 20", "C01 01 01", "M69 34 68"]


# ------------------------------------------------------------------ heure du jour et enregistrement
@pytest.mark.parametrize("value", ["", "00:00", "07:05", "23:59", " 14:30 "])
def test_a_valid_time_or_no_time_is_accepted(value):
    assert validate({"time": value}) == {"time": value.strip()}


@pytest.mark.parametrize("value", ["24:00", "7:05", "12:60", "midi", "12h30", 1230, ["12:00"]])
def test_a_wrong_time_is_refused(value):
    with pytest.raises(ErrantError, match="HH:MM"):
        validate({"time": value})


def _clock(monkeypatch, hour: int, minute: int, day: str = "2026-12-03"):
    fake = datetime(2026, 12, 3, hour, minute, tzinfo=TIMEZONE)
    monkeypatch.setattr(errants, "_now", lambda: fake)
    monkeypatch.setattr(errants, "local_date", lambda: day)


def test_the_daily_scan_is_due_from_the_chosen_minute_for_one_hour_only(tmp_path, monkeypatch):
    store = ErrantStore(str(tmp_path))
    _clock(monkeypatch, 13, 0)
    store.replace_settings({"time": "14:00"})
    due = []
    for hour, minute in ((13, 59), (14, 0), (14, 59), (15, 0)):
        _clock(monkeypatch, hour, minute)
        due.append(store.auto_due())
    assert due == [False, True, True, False]


def test_the_daily_scan_never_repeats_on_the_same_day_but_comes_back_tomorrow(tmp_path, monkeypatch):
    store = ErrantStore(str(tmp_path))
    _clock(monkeypatch, 13, 0)
    store.replace_settings({"time": "14:00"})
    _clock(monkeypatch, 14, 5)
    assert store.auto_due() is True
    store.mark_auto_done()
    assert store.auto_due() is False and store.next_auto() == "demain à 14:00"
    _clock(monkeypatch, 14, 5, day="2026-12-04")
    assert store.auto_due() is True


def test_a_time_already_passed_today_waits_for_tomorrow(tmp_path, monkeypatch):
    store = ErrantStore(str(tmp_path))
    _clock(monkeypatch, 14, 10)
    store.replace_settings({"time": "14:00"})  # enregistré 10 minutes après : pas de scan sur-le-champ
    assert store.auto_due() is False and store.next_auto() == "demain à 14:00"
    _clock(monkeypatch, 9, 0)
    store.replace_settings({"time": "14:00"})
    assert store.next_auto() == "aujourd'hui à 14:00"
    store.replace_settings({"time": ""})
    assert store.auto_due() is False and store.next_auto() == ""


def test_settings_and_the_last_survey_survive_a_restart(tmp_path):
    store = ErrantStore(str(tmp_path))
    store.replace_settings({"time": "03:30"})
    store.save_result([_entry("Ann", 5, "A01 01 01", "B02 02 02"), _entry("Bob", 9, "C03 03 03", faction="veyrs")], "manuel", True)
    again = ErrantStore(str(tmp_path))
    assert again.settings() == {"time": "03:30"}
    result = again.result()
    assert [(e["rank"], e["name"], e["points"]) for e in result["errants"]] == [(1, "Bob", 9), (2, "Ann", 5)]
    assert (result["planet_count"], result["complete"], result["source"]) == (3, True, "manuel")
    assert result["factions"] == {"noctes": 1, "veyrs": 1, "haldens": 0}


def test_the_last_scan_line_survives_a_restart_until_the_next_scan(tmp_path):
    """GRAZI-296 : après un redémarrage, « Dernier scan … » restait vide et faisait croire le relevé effacé."""
    store = ErrantStore(str(tmp_path))
    done = {**errant_scan.idle_status(), "source": "manuel", "started": "17:53:40", "finished": "18:16:58", "message": "terminé",
            "errants": 436, "planets": 2788, "points_read": 436, "complete": True}
    store.save_status(done)
    scan = errant_scan.ErrantScan(object(), ErrantStore(str(tmp_path)))
    assert scan.status() == {**done, "running": False}


def test_a_hand_edited_last_scan_line_is_cleaned(tmp_path):
    store = ErrantStore(str(tmp_path))
    store.save_status({"running": True, "message": "x" * 1000, "errants": 3, "sector": ["A"], 7: "clé"})
    assert ErrantStore(str(tmp_path)).last_status() == {"message": "x" * errants.MAX_STATUS_TEXT, "errants": 3}


# ------------------------------------------------------------------ API sans jeu
def test_the_api_starts_empty_and_saves_the_time(client):
    body = client.get("/api/errants").json()
    assert body["settings"] == {"time": ""} and body["status"]["running"] is False and body["result"]["errants"] == []
    saved = client.put("/api/errants", json={"time": "02:15"}).json()
    assert saved["settings"] == {"time": "02:15"} and saved["next_auto"]


def test_the_api_refuses_a_wrong_time_and_a_scan_without_game(client):
    res = client.put("/api/errants", json={"time": "25:99"})
    assert res.status_code == 422 and "HH:MM" in res.json()["detail"][0]
    res = client.post("/api/errants/start")
    assert res.status_code == 409 and "partie" in res.json()["detail"]


# ------------------------------------------------------------------ scan dans le faux jeu
@pytest.fixture(autouse=True)
def fast_lists(monkeypatch):
    monkeypatch.setattr(ruin_pages, "LIST_POLL_SECONDS", 0.03)


async def _no_measure(self, address):
    return []


@pytest.fixture(autouse=True)
def no_calibration(monkeypatch):
    """Le faux jeu ne sait pas recentrer la carte sur un Errant : sans relevé simulé, le calibrage échoue vite (sans attendre 5 s par recherche)."""
    monkeypatch.setattr(errant_calibration.Calibration, "_probe_safe", _no_measure)


def _row(owner, planet_no, address, points, faction="noctes"):
    return {"owner": owner, "faction": faction, "planet": f"{owner} {planet_no}", "address": address, "points": points}


def _map(many: int = 0) -> list[dict]:
    rows = [_row("Kairo-Vigie-378", 7, "M69 34 68", 981_686_996), _row("Kairo-Vigie-378", 2, "B05 10 20", 981_686_996),
            _row("Bryn-Socle-176", 3, "M69 37 24", 921_978_128, "haldens"), _row("Lyra-Voile-12", 1, "A05 10 20", 12_345, None),
            _row("Torek", 1, "M97 50 19", 770_674_908, "veyrs")]
    # beaucoup d'Errants dans une seule sous-zone (secteur C, 40 à 59) : la liste du jeu se charge 25 par 25
    return rows + [_row(f"Pop-{n:02d}", 1, f"C45 {n:02d} 10", 1_000 * (n + 1)) for n in range(many)]


def _short_map(monkeypatch) -> None:
    """Scan limité aux secteurs où le faux jeu a des Errants (A, B, C, M) : le scan complet A–Z n'est lancé qu'une fois (premier test)."""
    original = errant_scan.ErrantScan._options

    async def options(self, label):
        values = await original(self, label)
        return [v for v in values if v in "ABCM"] if label == errant_scan.SECTOR_SELECT else values

    monkeypatch.setattr(errant_scan.ErrantScan, "_options", options)


def _bot(client):
    return client.app.state.bot


def _start(client) -> dict:
    res = client.post("/api/errants/start")
    assert res.status_code == 200, res.text
    return res.json()


def _wait_end(client) -> dict:
    end = time.monotonic() + SCAN_SECONDS
    while time.monotonic() < end:
        body = client.get("/api/errants").json()
        if not body["status"]["running"]:
            return body
        time.sleep(0.2)
    raise AssertionError("le scan des Errants ne se termine pas")


def _checked(client) -> list[str]:
    filters = client.portal.call(_bot(client)._page.evaluate, "() => ruinFilters()")
    return [name for name, on in filters.items() if on]


def _forbidden(game) -> list[dict]:
    return [a for a in game.actions() if a["kind"] == "forbidden"]


def test_scan_opens_the_compact_galaxy_list_once(game_client, game, monkeypatch) -> None:
    game.set_errants(_map())
    _short_map(monkeypatch)
    scan = _bot(game_client).errant_scan
    game_client.portal.call(scan._ensure_galaxy)
    page = scan.page
    game_client.portal.call(page.set_viewport_size, {"width": 639, "height": 698})
    game_client.portal.call(page.evaluate, """() => {
        const style = document.createElement('style');
        style.textContent = 'body.closed [role=tablist] { display: none }';
        document.head.append(style);
        document.body.classList.add('closed');
        const button = document.createElement('button');
        button.className = 'continuous-map__mobile-list';
        button.setAttribute('aria-expanded', 'false');
        button.textContent = 'Liste';
        button.onclick = () => {
            window.openings = (window.openings || 0) + 1;
            button.setAttribute('aria-expanded', 'true');
            setTimeout(() => document.body.classList.remove('closed'), 150);
        };
        document.body.prepend(button);
    }""")
    _start(game_client)
    body = _wait_end(game_client)
    assert body["status"]["complete"], body["status"]
    assert body["status"]["points_read"] == 4
    assert game_client.portal.call(page.evaluate, "window.openings") == 1
    assert _forbidden(game) == []


def test_a_scan_lists_every_errant_ranked_by_points_with_all_its_positions(game_client, game):
    game.set_errants(_map(many=30))  # 30 Errants dans une sous-zone : la liste du jeu se charge 25 par 25
    scan = _bot(game_client).errant_scan
    game_client.portal.call(scan._open_sectors)  # première visite : ouvre la Galaxie
    wanted = ["Planètes de joueurs", "Ruines"]
    game_client.portal.call(scan._filters, wanted)  # le joueur ne voulait que ces deux-là
    assert _start(game_client)["status"]["running"] is True
    body = _wait_end(game_client)
    status, result = body["status"], body["result"]
    assert status["message"] == "terminé" and status["complete"] is True and status["errors"] == 0, status
    top = [(e["rank"], e["name"], e["points"], e["faction"]) for e in result["errants"][:4]]
    assert top == [(1, "Kairo-Vigie-378", 981_686_996, "noctes"), (2, "Bryn-Socle-176", 921_978_128, "haldens"),
                   (3, "Torek", 770_674_908, "veyrs"), (4, "Pop-29", 30_000, "noctes")]
    lyra = next(e for e in result["errants"] if e["name"] == "Lyra-Voile-12")  # faction illisible (pas d'avatar) : classé quand même
    assert (lyra["faction"], lyra["rank"], len(result["errants"])) == ("", 22, 4 + 30)  # 3 grands + 18 « Pop » plus riches
    kairo = result["errants"][0]
    assert [(p["planet"], p["address"]) for p in kairo["planets"]] == [("Kairo-Vigie-378 2", "B05 10 20"), ("Kairo-Vigie-378 7", "M69 34 68")]
    assert (result["planet_count"], result["source"], result["complete"]) == (35, "manuel", True)
    assert result["factions"] == {"noctes": 31, "veyrs": 1, "haldens": 1}
    assert (status["errants"], status["planets"], status["points_read"]) == (34, 35, 34)  # une lecture de points par Errant, pas par planète
    assert status["zone_done"] == status["zone_total"] == 26 * 5
    assert _forbidden(game) == []  # jamais de clic sur le nom (fiche du joueur)
    assert _checked(game_client) == wanted  # filtres du joueur remis


def test_each_scan_launch_forgets_the_probed_planets_but_keeps_the_probe_settings(game_client, game):
    """GRAZI-219 : un nouveau scan efface la liste des Errants retenus et la mémoire du sondage ; les réglages restent."""
    game.set_errants(_map())
    probes = _bot(game_client).probes
    probes.replace_settings({"planet": "", "count": 7, "method": "sonde", "minimums": {"Fer": 1, "Cristal": 0, "Éther": 0}, "delay_hours": 12})
    entry = {"name": "Errant-1", "planet": "Errant-1 1", "faction": "noctes", "points": 10}
    probes.record("M69 01 10", entry, "done", "pilier", {"Fer": 5, "Cristal": 0, "Éther": 0}, True, "")
    assert len(probes.retained()) == 1
    _start(game_client)
    _wait_end(game_client)
    assert probes.records() == {} and probes.retained() == []
    assert (probes.settings()["count"], probes.settings()["method"]) == (7, "sonde")
    assert any("mémoire du sondage effacée (1 planète" in e["msg"] for e in _bot(game_client).logs(200))


def test_an_expired_sector_view_is_reloaded_and_the_scan_goes_on(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map(), expire=True)
    _start(game_client)
    body = _wait_end(game_client)
    assert body["status"]["message"] == "terminé" and body["status"]["errors"] == 0, body["status"]
    assert [e["name"] for e in body["result"]["errants"]] == ["Kairo-Vigie-378", "Bryn-Socle-176", "Torek", "Lyra-Voile-12"]


def test_a_view_that_expires_between_two_point_readings_is_reloaded(game_client, game, monkeypatch):
    """GRAZI-157 : sur Kael, la consultation expirait pendant la lecture des points ; la ligne n'était plus là et la lecture ratait."""
    _short_map(monkeypatch)
    game.set_errants(_map(many=3), expire="retour")
    _start(game_client)
    body = _wait_end(game_client)
    status = body["status"]
    assert status["message"] == "terminé" and status["errors"] == 0, status
    assert status["points_read"] == status["errants"] == 7, status
    assert all(e["points"] is not None for e in body["result"]["errants"])


def test_an_unreadable_point_says_why_in_the_journal(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map(many=3))
    monkeypatch.setattr(errant_scan.ErrantScan, "_wait_panel", lambda self, row: _none())
    _start(game_client)
    _wait_end(game_client)
    lines = [e["msg"] for e in _bot(game_client).events(100) if "illisibles" in e["msg"]]
    assert lines and all("fiche non affichée" in line for line in lines), lines


def test_a_second_scan_is_refused_while_one_is_running(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map(many=30))
    _start(game_client)
    res = game_client.post("/api/errants/start")
    assert res.status_code == 409 and "déjà en cours" in res.json()["detail"]
    assert _wait_end(game_client)["status"]["complete"] is True


def test_a_stopped_scan_keeps_the_previous_complete_survey(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map())
    _start(game_client)
    first = _wait_end(game_client)["result"]
    game.set_errants([_row("Nouveau", 1, "A01 01 01", 5)])
    _start(game_client)
    end = time.monotonic() + 30
    while game_client.get("/api/errants").json()["status"]["zone_done"] < 1 and time.monotonic() < end:
        time.sleep(0.05)
    game_client.post("/api/errants/stop")
    body = _wait_end(game_client)
    assert body["status"]["message"].startswith("interrompu") and body["status"]["complete"] is False
    assert body["result"]["scanned_at"] == first["scanned_at"] and len(body["result"]["errants"]) == 4  # ancien classement gardé


def test_a_first_scan_stopped_midway_still_shows_what_was_found(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map())
    _start(game_client)
    end = time.monotonic() + 30
    while game_client.get("/api/errants").json()["status"]["errants"] < 1 and time.monotonic() < end:
        time.sleep(0.05)
    game_client.post("/api/errants/stop")
    body = _wait_end(game_client)
    assert body["result"]["errants"] and body["result"]["complete"] is False


def test_a_scan_with_an_unreadable_sector_view_is_stopped_after_repeated_failures(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map(many=3))
    monkeypatch.setattr(errant_scan.ErrantScan, "_wait_panel", lambda self, row: _none())  # la fiche ne s'affiche jamais
    _start(game_client)
    body = _wait_end(game_client)
    assert "5 lectures de points ratées" in body["status"]["message"] and body["status"]["errors"] >= 5, body["status"]


async def _none():
    return None


# ------------------------------------------------------------------ scan planifié
def test_the_chosen_time_starts_one_scan_and_marks_the_day(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map())
    bot = _bot(game_client)
    monkeypatch.setattr(bot.errants, "auto_due", lambda: True)

    async def tick():
        bot.errant_scan.tick()

    game_client.portal.call(tick)
    body = _wait_end(game_client)
    assert body["status"]["source"] == "planifié" and body["status"]["complete"] is True and body["result"]["source"] == "planifié"
    assert bot.errants._state["last_auto_day"] == errants.local_date()  # entrepris : pas de seconde fois aujourd'hui


def test_the_chosen_time_waits_when_the_game_is_not_available(client, monkeypatch):
    bot = _bot(client)
    monkeypatch.setattr(bot.errants, "auto_due", lambda: True)
    bot.errant_scan.tick()
    bot.errant_scan.tick()
    assert bot.errant_scan.running is False and bot.errants._state["last_auto_day"] == ""  # pas marqué : il reste en attente
    assert sum("le scan attend" in m["msg"] for m in bot.logs()) == 1  # une seule ligne dans le journal par jour


# ------------------------------------------------------------------ scan hors planning
def _close_by_planning(client):
    """Bot sur ON sans aucune plage : la supervision ferme la page du jeu (comme à la fin d'une plage)."""
    bot = _bot(client)
    bot.planning.replace({"enabled": True, "days": {}, "offset_min": 0, "offset_max": 0})
    bot.scheduler._on = True  # ON sans lancer la boucle : le test pilote lui-même la supervision
    assert client.portal.call(bot.supervisor.ensure_ready) == "hors planning — aucune plage prévue"
    assert bot._page.url == "about:blank"
    return bot


async def _supervise_until_scan_ends(bot) -> None:
    """Ce que fait la boucle du bot : la supervision tourne pendant le scan, puis une dernière fois quand il est fini."""
    while bot.errant_scan.running:
        await bot.supervisor.ensure_ready()
        await asyncio.sleep(0.2)
    await bot.supervisor.ensure_ready()


def test_a_manual_scan_outside_the_planning_reopens_the_game_then_closes_it(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map())
    bot = _close_by_planning(game_client)
    try:
        assert _start(game_client)["status"]["running"] is True  # plus de refus « pas dans une partie »
        game_client.portal.call(_supervise_until_scan_ends, bot)
        body = _wait_end(game_client)
        assert body["status"]["complete"] is True and body["status"]["message"] == "terminé", body["status"]
        assert [e["name"] for e in body["result"]["errants"]][:2] == ["Kairo-Vigie-378", "Bryn-Socle-176"]
        assert bot._page.url == "about:blank"  # le planning reprend la main : le jeu est refermé
        assert bot.planning_pause() == "hors planning — aucune plage prévue"
    finally:
        bot.scheduler._on = False


def test_the_chosen_time_starts_the_scan_outside_the_planning(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map())
    bot = _close_by_planning(game_client)
    monkeypatch.setattr(bot.errants, "auto_due", lambda: True)
    try:
        async def tick_and_supervise():
            bot.errant_scan.tick()
            await _supervise_until_scan_ends(bot)

        game_client.portal.call(tick_and_supervise)
        body = _wait_end(game_client)
        assert body["status"]["source"] == "planifié" and body["status"]["complete"] is True, body["status"]
        assert bot.errants._state["last_auto_day"] == errants.local_date()
    finally:
        bot.scheduler._on = False


def test_a_scan_outside_the_planning_is_still_refused_under_manual_control(game_client):
    bot = _close_by_planning(game_client)
    try:
        bot._manual = True
        res = game_client.post("/api/errants/start")
        assert res.status_code == 409 and "manuel" in res.json()["detail"]
    finally:
        bot._manual = False
        bot.scheduler._on = False


def test_a_scan_outside_the_planning_gives_up_when_the_game_does_not_reopen(game_client, monkeypatch):
    bot = _close_by_planning(game_client)
    monkeypatch.setattr(errant_scan, "GAME_WAIT_SECONDS", 0.5)  # personne ne supervise : le jeu reste fermé
    monkeypatch.setattr(errant_scan, "GAME_POLL_SECONDS", 0.1)
    try:
        _start(game_client)
        body = _wait_end(game_client)
        assert body["status"]["complete"] is False and "pas rouvert" in body["status"]["message"], body["status"]
    finally:
        bot.scheduler._on = False


# ------------------------------------------------------------------ regroupement par planète
TRUE_SCALE = (5.2, -4.4)
TRUE_ORIGINS = {"M": (1000.0, 200.0), "B": (-9000.0, 3000.0), "A": (-4000.0, -6000.0)}


def _true_measures(anchor: str) -> list[tuple[str, float, float]]:
    """Ce que la carte du vrai jeu livrerait autour de l'adresse cherchée : quelques objets du même secteur, positions réelles."""
    letter = anchor[0]
    out = []
    for address in (anchor, f"{letter}05 11 11", f"{letter}12 40 70", f"{letter}33 80 05"):
        _, x, y = units(address)
        out.append((address, TRUE_ORIGINS[letter][0] + TRUE_SCALE[0] * x, TRUE_ORIGINS[letter][1] + TRUE_SCALE[1] * y))
    return out


def _my_planets(client) -> None:
    _bot(client).supervisor.scanned_planets = [{"name": "Colonie 1", "coords": "M69 40 10"}, {"name": "Colonie 2", "coords": "A05 12 22"}]


def test_the_scan_places_the_sectors_and_groups_the_errants_by_nearest_planet(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    probed: list[str] = []

    async def measures(self, address):
        probed.append(address)
        return _true_measures(address)

    monkeypatch.setattr(errant_calibration.Calibration, "_probe_safe", measures)
    game.set_errants(_map())
    _my_planets(game_client)
    _start(game_client)
    body = _wait_end(game_client)
    assert body["status"]["complete"] is True and body["status"]["errors"] == 0, body["status"]
    assert probed == ["M69 40 10", "A05 12 22", "B05 10 20"]  # une recherche par secteur, planètes du joueur d'abord
    groups = body["groups"]
    assert groups["calibrated"] is True and groups["residual"] < 1
    names = {g["planet"]: [(e["name"], e["address"]) for e in g["entries"]] for g in groups["planets"]}
    assert names == {"Colonie 1": [("Kairo-Vigie-378", "M69 34 68"), ("Bryn-Socle-176", "M69 37 24"), ("Torek", "M97 50 19")],
                     "Colonie 2": [("Kairo-Vigie-378", "B05 10 20"), ("Lyra-Voile-12", "A05 10 20")]}  # Kairo : une fois par planète
    assert groups["unknown"] == []
    assert _bot(game_client).errants.geometry() is not None


def test_the_calibration_is_kept_between_scans_and_after_a_restart(game_client, game, monkeypatch, tmp_path):
    _short_map(monkeypatch)

    async def measures(self, address):
        return _true_measures(address)

    monkeypatch.setattr(errant_calibration.Calibration, "_probe_safe", measures)
    game.set_errants(_map())
    _start(game_client)
    _wait_end(game_client)
    geo = _bot(game_client).errants.geometry()
    store = errants.ErrantStore(str(tmp_path))
    store.save_geometry(geo)
    assert errants.ErrantStore(str(tmp_path)).geometry().to_dict() == geo.to_dict()


def test_a_failed_calibration_leaves_the_ranking_and_the_scan_complete(game_client, game, monkeypatch):
    _short_map(monkeypatch)
    game.set_errants(_map())
    _my_planets(game_client)
    _start(game_client)
    body = _wait_end(game_client)
    assert body["status"]["complete"] is True and body["result"]["complete"] is True and len(body["result"]["errants"]) == 4
    assert body["groups"]["calibrated"] is False and len(body["groups"]["unknown"]) == 5  # 5 planètes d'Errants, aucune position
    assert any("calibrage des secteurs impossible" in m["msg"] for m in _bot(game_client).logs())


def test_a_stop_during_the_calibration_keeps_the_survey(game_client, game, monkeypatch):
    _short_map(monkeypatch)

    async def stopped(self, address):
        self.stop()
        await self._guard()
        return []

    monkeypatch.setattr(errant_calibration.Calibration, "_probe_safe", stopped)
    game.set_errants(_map())
    _start(game_client)
    body = _wait_end(game_client)
    assert body["status"]["complete"] is True and len(body["result"]["errants"]) == 4  # le relevé est complet, déjà gardé
    assert any("calibrage interrompu" in m["msg"] for m in _bot(game_client).logs())


def test_the_api_gives_empty_groups_without_planets_or_survey(client):
    groups = client.get("/api/errants").json()["groups"]
    assert groups == {"planets": [], "unknown": [], "calibrated": False, "residual": None}


# ------------------------------------------------------------------ lecture des fenêtres de la carte pendant le calibrage
class _Reply:
    def __init__(self, url: str, payload) -> None:
        self.url, self._payload = url, payload

    async def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakePage:
    """Page minimale : les réponses du jeu sont émises quand le bot « cherche » l'adresse."""
    def __init__(self) -> None:
        self.listeners: list = []

    def on(self, event, callback) -> None:
        assert event == "response"
        self.listeners.append(callback)

    def remove_listener(self, event, callback) -> None:
        self.listeners.remove(callback)


def _probe_with(replies: list[_Reply], monkeypatch):
    page, searched = _FakePage(), []

    class Probe(errant_calibration.Calibration):
        def __init__(self) -> None:  # noqa: D107 — pas de navigateur dans ce test
            pass

        async def search_ruin(self, address, submit=True):
            searched.append(submit)
            for reply in replies:
                for callback in page.listeners:
                    callback(reply)

    Probe.page = page  # type: ignore[attr-defined]
    monkeypatch.setattr(errant_calibration, "SETTLE_SECONDS", 0)
    return Probe(), page, searched


def test_the_probe_reads_the_positions_of_every_detailed_window_and_ignores_the_rest(monkeypatch):
    window = errant_calibration.WINDOW_PATH
    detail = {"projection": {"mode": "DETAIL", "boundsMilli": [[0, 0], [2000, 2000]],
                             "objects": [{"kind": "PVE_PLANET", "address": "M69 34 68", "positionMilli": [7000, 8000]}]}}
    replies = [_Reply("https://x/other", detail), _Reply("https://x" + window, RuntimeError("illisible")),
               _Reply("https://x" + window, {"projection": {"mode": "SUMMARY", "objects": []}}), _Reply("https://x" + window, detail)]
    probe, page, searched = _probe_with(replies, monkeypatch)
    got = asyncio.run(probe._probe("M69 40 10"))
    assert got == [("M69 34 68", 7.0, 8.0), ("M69 40 10", 1.0, 1.0)]  # l'objet lu + le centre (la cible est masquée par un filtre)
    assert page.listeners == [] and searched == [False]  # l'écoute est toujours retirée ; recherche sans Entrée


def test_the_probe_returns_nothing_when_the_map_is_only_a_summary(monkeypatch):
    summary = _Reply("https://x" + errant_calibration.WINDOW_PATH, {"projection": {"mode": "SUMMARY", "objects": []}})
    probe, _, _ = _probe_with([summary], monkeypatch)
    assert asyncio.run(probe._probe("M69 40 10")) == []


# ------------------------------------------------------------------ GRAZI-196 : une erreur du navigateur n'arrête plus tout le scan
def test_an_error_is_described_with_its_type_its_place_and_its_message():
    from playwright.async_api import Error as PlaywrightError

    try:
        raise PlaywrightError("Locator.select_option: Timeout 30000ms exceeded.\nCall log:\n  - waiting for element")
    except PlaywrightError as exc:
        text = errants.describe_error(exc)
    assert text.startswith("Error : ")  # aucune fonction du bot dans la trace : pas de « dans … »
    assert "Timeout 30000ms exceeded." in text and "Call log" not in text
    assert errants.describe_error(ValueError()) == "ValueError : sans message"


def test_a_browser_error_during_one_step_is_retried_and_the_scan_finishes(game_client, game, monkeypatch):
    from playwright.async_api import Error as PlaywrightError

    _short_map(monkeypatch)
    game.set_errants(_map(many=3))
    original, failed = errant_scan.ErrantScan._choose, []

    async def choose(self, label, value):
        if label == errant_scan.SUBZONE_SELECT and not failed and self._status["sector"] == "C":
            failed.append(value)
            raise PlaywrightError("Execution context was destroyed")
        await original(self, label, value)

    monkeypatch.setattr(errant_scan.ErrantScan, "_choose", choose)
    monkeypatch.setattr(errant_scan, "RECOVER_PAUSE_SECONDS", 0.1)
    _start(game_client)
    body = _wait_end(game_client)
    status = body["status"]
    assert failed and status["message"] == "terminé" and status["complete"] is True, status
    assert status["errors"] == 1 and status["points_read"] == status["errants"] == 7, status
    assert any("Execution context was destroyed" in e["msg"] and "reprise" in e["msg"] for e in _bot(game_client).events(50))


def test_a_step_that_keeps_failing_stops_the_scan_and_says_why(game_client, game, monkeypatch):
    from playwright.async_api import Error as PlaywrightError

    _short_map(monkeypatch)
    game.set_errants(_map())

    async def choose(self, label, value):
        raise PlaywrightError("Target closed")

    monkeypatch.setattr(errant_scan.ErrantScan, "_choose", choose)
    monkeypatch.setattr(errant_scan, "RECOVER_PAUSE_SECONDS", 0.1)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert status["message"] == "erreur (Error)" and status["complete"] is False, status
    messages = [e["msg"] for e in _bot(game_client).events(50)]
    assert sum("essai" in m and "Target closed" in m for m in messages) == errant_scan.MAX_STEP_TRIES
    assert any("erreur imprévue — Error" in m and "Target closed" in m for m in messages), messages


def test_a_line_masked_for_the_fast_click_is_clicked_the_normal_way(game_client, game, monkeypatch):
    """GRAZI-196 : si le clic rapide dit « masquée », le clic normal (souris) prend le relais et les points sont lus."""
    _short_map(monkeypatch)
    game.set_errants(_map(many=3))
    monkeypatch.setattr(errant_scan, "CLICK_LINE_JS", "() => 'hidden'")
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert status["message"] == "terminé" and status["errors"] == 0, status
    assert status["points_read"] == status["errants"] == 7, status


def test_a_line_that_vanishes_during_the_click_is_retried_without_stopping_the_scan(game_client, game, monkeypatch):
    """GRAZI-196 : le jeu rafraîchit sa liste pendant le clic (« Element is not attached to the DOM ») : la lecture est refaite."""
    from playwright.async_api import Error as PlaywrightError

    _short_map(monkeypatch)
    game.set_errants(_map(many=3))
    monkeypatch.setattr(errant_scan, "CLICK_LINE_JS", "() => 'hidden'")
    original, failed = errant_scan.human.click, []

    async def click(page, locator, settings, *args, **kwargs):
        if not failed and await locator.evaluate("e => e.hasAttribute('data-bot-errant')"):
            failed.append(1)
            raise PlaywrightError("Locator.scroll_into_view_if_needed: Element is not attached to the DOM")
        await original(page, locator, settings, *args, **kwargs)

    monkeypatch.setattr(errant_scan.human, "click", click)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert failed and status["message"] == "terminé" and status["errors"] == 0, status
    assert status["points_read"] == status["errants"] == 7, status

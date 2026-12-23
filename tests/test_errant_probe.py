"""Sondage automatique des Errants classés (GRAZI-166) : règles de choix des cibles (sans resonder les mêmes), seuils, lecture des rapports
de la Messagerie, puis séances complètes dans le faux jeu (Pilier = Drone, Sonde) avec la liste des Errants retenus."""

import time
from datetime import datetime, timedelta

import pytest

from app import errant_probe, probe_store
from app.probe_reports import fresh_rows, parse_full_time, parse_row_time, read_resources, subject_planet
from app.probe_store import ProbeError, ProbeStore, exceeds, is_fresh, pick_targets, validate
from app.planning import TIMEZONE
from app.spy import read_amount

EGIDE = "6-79-Egide"
SETTINGS = {"planet": EGIDE, "count": 50, "method": "pilier", "minimums": {"Fer": 1_000_000, "Cristal": 0, "Éther": 0}, "delay_hours": 24,
            "factions": ["noctes", "veyrs", "haldens"], "nearest_first": False}
SESSION_SECONDS = 120
NOW = datetime(2026, 12, 6, 10, 0, tzinfo=TIMEZONE)


def _stamp(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).strftime(probe_store.STAMP)


def _entry(n: int) -> dict:
    return {"name": f"Errant-{n}", "rank": n, "faction": "noctes", "points": 1000 - n, "planet": f"Errant-{n} 1", "address": f"M69 {n:02d} 10", "distance": 10.0 * n}


def _record(address: str, status: str, hours_ago: float, method: str = "pilier") -> dict:
    return {"address": address, "status": status, "method": method, "at": _stamp(hours_ago)}


# ------------------------------------------------------------------ réglages
def test_valid_settings_are_kept_and_unknown_planets_are_refused():
    assert validate(SETTINGS)["count"] == 50
    with pytest.raises(ProbeError, match="Planète inconnue"):
        validate(SETTINGS, ["Autre"])


@pytest.mark.parametrize("patch,message", [({"count": 0}, "Nombre de cibles"), ({"count": 2001}, "Nombre de cibles"), ({"method": "flotte"}, "Moyen"),
                                           ({"delay_hours": 0}, "Délai"), ({"minimums": {"Fer": -1}}, "Minimum de Fer"),
                                           ({"minimums": {"Cristal": 1.5}}, "Minimum de Cristal"), ({"minimums": []}, "Minimums")])
def test_wrong_settings_are_refused(patch, message):
    with pytest.raises(ProbeError, match=message):
        validate({**SETTINGS, **patch})


def test_one_resource_above_its_minimum_is_enough_and_a_zero_minimum_is_ignored():
    minimums = {"Fer": 1000, "Cristal": 500, "Éther": 0}
    assert exceeds({"Fer": 10, "Cristal": 500, "Éther": 10**9}, minimums) is True  # Cristal atteint son minimum
    assert exceeds({"Fer": 10, "Cristal": 499, "Éther": 10**9}, minimums) is False  # l'Éther n'est pas réglé : il ne compte pas
    assert exceeds({"Fer": 10**9}, {"Fer": 0, "Cristal": 0, "Éther": 0}) is False


# ------------------------------------------------------------------ factions (GRAZI-183)
def _faction_entries() -> list[dict]:
    return [{**_entry(1), "faction": "noctes"}, {**_entry(2), "faction": "veyrs"}, {**_entry(3), "faction": "haldens"},
            {**_entry(4), "faction": ""}, {**_entry(5), "faction": "veyrs"}]


def test_all_factions_are_checked_by_default_and_old_files_keep_working():
    assert validate(SETTINGS)["factions"] == ["noctes", "veyrs", "haldens"]
    assert validate({**SETTINGS, "factions": ["haldens", "noctes", "noctes"]})["factions"] == ["noctes", "haldens"]  # ordre fixe, sans doublon


@pytest.mark.parametrize("factions,message", [([], "au moins une faction"), (["pirates"], "Factions : parmi"), ("noctes", "Factions : parmi")])
def test_a_wrong_faction_choice_is_refused(factions, message):
    with pytest.raises(ProbeError, match=message):
        validate({**SETTINGS, "factions": factions})


def test_no_target_is_taken_in_an_unchecked_faction():
    entries = _faction_entries()
    left = pick_targets(entries, {}, "pilier", 24, NOW, False, ["veyrs"])
    assert [e["rank"] for e in left] == [2, 5]  # ni Noctes, ni Haldens, ni la faction illisible
    left = pick_targets(entries, {}, "pilier", 24, NOW, False, ["noctes", "haldens"])
    assert [e["rank"] for e in left] == [1, 3]


def test_with_every_faction_checked_nothing_is_filtered_even_an_unreadable_faction():
    entries = _faction_entries()
    assert len(pick_targets(entries, {}, "pilier", 24, NOW, False, ["noctes", "veyrs", "haldens"])) == 5
    assert len(pick_targets(entries, {}, "pilier", 24, NOW)) == 5


def test_the_faction_choice_is_kept_between_runs_and_counts_the_available_targets(tmp_path):
    store = ProbeStore(str(tmp_path))
    store.replace_settings({**SETTINGS, "factions": ["veyrs"]})
    assert ProbeStore(str(tmp_path)).settings()["factions"] == ["veyrs"]
    assert store.available(_faction_entries()) == 2


# ------------------------------------------------------------------ ne jamais resonder les mêmes
def test_a_second_session_of_50_starts_after_the_first_50():
    entries = [_entry(n) for n in range(1, 101)]
    records = {e["address"]: _record(e["address"], "done", 2) for e in entries[:50]}
    left = pick_targets(entries, records, "pilier", 24, NOW)
    assert [e["rank"] for e in left[:2]] == [51, 52] and len(left) == 50


def test_a_bigger_session_can_take_the_first_ones_again_when_asked():
    entries = [_entry(n) for n in range(1, 101)]
    records = {e["address"]: _record(e["address"], "done", 2) for e in entries[:50]}
    assert len(pick_targets(entries, records, "pilier", 24, NOW, reuse=True)) == 100


def test_a_target_probed_long_ago_is_probed_again():
    entries = [_entry(1), _entry(2)]
    records = {entries[0]["address"]: _record(entries[0]["address"], "done", 25), entries[1]["address"]: _record(entries[1]["address"], "done", 23)}
    assert [e["rank"] for e in pick_targets(entries, records, "pilier", 24, NOW)] == [1]
    assert pick_targets(entries, records, "pilier", 48, NOW) == []  # un délai plus long garde les deux


def test_a_refusal_is_only_remembered_for_the_same_method():
    refused = _record("M69 01 10", "closed", 1, method="pilier")
    assert is_fresh(refused, "pilier", 24, NOW) is True  # piliers fermés : inutile de redemander au Drone
    assert is_fresh(refused, "sonde", 24, NOW) is False  # la Sonde n'est pas concernée
    assert is_fresh(refused, "pilier", 24, NOW, reuse=True) is True  # « reprendre » ne concerne que les rapports déjà lus
    assert is_fresh({"status": "done", "method": "pilier", "at": "illisible"}, "pilier", 24, NOW) is False


# ------------------------------------------------------------------ enregistrement
def test_records_sessions_and_thresholds_are_kept_between_runs(tmp_path):
    store = ProbeStore(str(tmp_path))
    store.replace_settings(SETTINGS)
    store.record("M69 01 10", _entry(1), "done", "pilier", {"Fer": 5_000_000, "Cristal": 1, "Éther": 1}, True, "")
    store.record("M69 02 10", _entry(2), "done", "pilier", {"Fer": 10, "Cristal": 1, "Éther": 1}, False, "")
    store.record("M69 03 10", _entry(3), "closed", "pilier")
    for n in range(40):
        store.add_session({"started": f"{n}"})
    again = ProbeStore(str(tmp_path))
    assert again.settings() == SETTINGS and [r["name"] for r in again.retained()] == ["Errant-1"]
    assert len(again.sessions()) == probe_store.MAX_SESSIONS and again.sessions()[-1]["started"] == "39"
    again.replace_settings({**SETTINGS, "minimums": {"Fer": 5, "Cristal": 0, "Éther": 0}})  # un seuil plus bas retient aussi Errant-2, sans resonder
    assert {r["name"] for r in again.retained()} == {"Errant-1", "Errant-2"}


def test_a_store_without_a_folder_works_in_memory():
    store = ProbeStore(None)
    store.record("M69 01 10", _entry(1), "done", "sonde", {"Fer": 1, "Cristal": 1, "Éther": 1}, False, "")
    assert store.persistent is False and store.records()["M69 01 10"]["method"] == "sonde"


# ------------------------------------------------------------------ rapports de la Messagerie
def test_the_game_dates_are_read_to_the_minute():
    assert parse_row_time("06/12 09:54", NOW) == datetime(2026, 12, 6, 9, 54, tzinfo=TIMEZONE)
    assert parse_row_time("31/12 23:59", NOW) == datetime(2025, 12, 31, 23, 59, tzinfo=TIMEZONE)  # dans le futur : année précédente
    assert parse_row_time("n'importe quoi", NOW) is None and parse_row_time("32/13 99:99", NOW) is None
    assert parse_full_time("06/12/2026 09:54") == datetime(2026, 12, 6, 9, 54, tzinfo=TIMEZONE) and parse_full_time("06/12 09:54") is None


def test_the_subject_gives_the_planet():
    assert subject_planet("Rapport de sonde : Aster-Songe-205 4") == "Aster-Songe-205 4"
    assert subject_planet("Rapport de drone : Kairo 7") == "Kairo 7" and subject_planet("Message du chef") == ""


def test_only_reports_after_the_launch_are_taken():
    rows = [{"address": "M59 67 97", "time": "06/12 10:05"}, {"address": "M59 00 00", "time": "06/12 10:05"}, {"address": "M59 67 97", "time": "06/12 10:04"},
            {"address": "M59 67 97", "time": "06/12 09:54"}]
    launched = datetime(2026, 12, 6, 10, 5, 40, tzinfo=TIMEZONE)
    assert fresh_rows(rows, "M59 67 97", launched, launched) == [0, 2]  # le rapport de 09:54 est ancien ; celui de 10:04 est dans la marge d'une minute


def test_resources_are_read_by_label_or_by_the_game_order():
    lines = [{"label": "Fer", "value": "16 923 500"}, {"label": "Cristal", "value": "13 524 521"}, {"label": "Éther", "value": "5 475 424"}]
    expected = {"Fer": 16_923_500, "Cristal": 13_524_521, "Éther": 5_475_424}
    assert read_resources(lines, read_amount) == expected
    assert read_resources([{"label": "", "value": ln["value"]} for ln in lines], read_amount) == expected  # étiquettes illisibles : ordre du jeu
    assert read_resources(list(reversed(lines)), read_amount) == expected  # étiquettes lues : l'ordre ne compte pas
    assert read_resources(lines[:2], read_amount) is None and read_resources([*lines[:2], {"label": "Éther", "value": "?"}], read_amount) is None


# ------------------------------------------------------------------ séances dans le faux jeu
def _scan(client):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3


def _row(n: int, **extra) -> dict:
    return {"owner": f"Errant-{n}", "faction": "noctes", "planet": f"Errant-{n} 1", "address": f"M69 {n:02d} 10", "points": 1000 - n,
            "spy": {"Fer": 10, "Cristal": 10, "Éther": 10}, **extra}


def _prepare(client, game, rows: list[dict]) -> None:
    """Faux jeu avec ces Errants, et scan des Errants simulé : le classement de la planète de départ est la liste donnée."""
    _scan(client)
    game.set_errants(rows)
    entries = [{"name": r["owner"], "rank": i, "faction": r["faction"], "points": r["points"], "planet": r["planet"], "address": r["address"],
                "distance": float(i)} for i, r in enumerate(rows, start=1)]
    client.app.state.bot.errant_probe.entries = lambda planet: entries if planet == EGIDE else []


@pytest.fixture(autouse=True)
def quick_mailbox(monkeypatch):
    """Le faux jeu livre ses rapports de sonde en quelques secondes : on relit la Messagerie chaque seconde, pas toutes les 5 s."""
    monkeypatch.setattr(errant_probe, "POLL_SECONDS", 1)


def _put(client, **patch) -> dict:
    res = client.put("/api/errants/probe", json={**SETTINGS, **patch})
    assert res.status_code == 200, res.text
    return res.json()


def _start(client, reuse: bool = False) -> dict:
    res = client.post("/api/errants/probe/start", json={"reuse": reuse})
    assert res.status_code == 200, res.text
    return res.json()


def _wait_end(client) -> dict:
    end = time.monotonic() + SESSION_SECONDS
    while time.monotonic() < end:
        body = client.get("/api/errants/probe").json()
        if not body["status"]["running"]:
            return body
        time.sleep(0.3)
    raise AssertionError("la séance de sondage ne se termine pas")


def _of(game, kind):
    return [a for a in game.actions() if a["kind"] == kind]


def test_a_pillar_session_probes_in_ranking_order_keeps_every_report_and_lists_the_rich_errants(game_client, game):
    rows = [_row(1, spy={"Fer": 5_000_000, "Cristal": 1, "Éther": 1}), _row(2, closed=True), _row(3, drone_off=True), _row(4)]
    _prepare(game_client, game, rows)
    _put(game_client)
    game_client.post("/api/bot/start")
    started = _start(game_client)
    assert started["status"]["running"] is True and started["bot_on"] is False  # les autres fonctionnalités s'arrêtent
    body = _wait_end(game_client)
    status = body["status"]
    assert status["message"] == "terminé", status
    assert (status["probed"], status["over"], status["skipped"], status["errors"]) == (2, 1, 2, 0)  # 1 et 4 sondés ; 2 fermé, 3 grisé
    assert [a["planet"] for a in _of(game, "drone")] == ["Errant-1 1", "Errant-2 1", "Errant-4 1"]  # dans l'ordre du classement
    assert _of(game, "spy_delete") == [] and _of(game, "sonde") == []  # aucun rapport supprimé, aucune sonde
    assert [(r["name"], r["resources"]["Fer"]) for r in body["retained"]] == [("Errant-1", 5_000_000)]
    assert body["counts"] == {"classified": 4, "in_factions": 4, "available": 0, "probed": 2, "retained": 1}  # 2 refus récents mémorisés : plus rien à tenter
    assert body["sessions"][0]["probed"] == 2 and body["sessions"][0]["method"] == "pilier"
    assert game_client.get("/api/errants/probe").json()["bot_on"] is False


def test_each_probed_planet_gets_a_line_with_the_time_of_every_step(game_client, game):
    """GRAZI-176 : le journal donne, par planète, la durée de chaque étape (pour savoir où le temps se perd)."""
    _prepare(game_client, game, [_row(1), _row(2)])
    _put(game_client)
    _start(game_client)
    _wait_end(game_client)
    lines = [e["msg"] for e in game_client.app.state.bot.logs(200) if "durées de" in e["msg"]]
    assert len(lines) == 2, lines
    for step in ("message précédent", "collage adresse", "ligne de la planète", "clic Drone", "réponse du jeu", "lecture du rapport",
                 "clic : clic par le code", "fermeture du rapport", "total"):
        assert step in lines[0], lines[0]
    assert "frappe adresse" not in lines[0] and "pause après résultat" not in lines[0], lines[0]  # collée d'un coup, sans pause
    assert "clic : défilement" not in lines[0] and "déplacement souris" not in lines[0], lines[0]  # clics envoyés par le code du jeu


def test_an_address_the_game_ignores_when_pasted_is_typed_key_by_key(game_client, game, monkeypatch):
    """GRAZI-176 : si le collage ne fait rien dans le vrai jeu, le bot retape l'adresse comme avant."""
    async def nothing(page, text):
        return None

    monkeypatch.setattr("app.human.paste_text", nothing)
    monkeypatch.setattr("app.ruin_pages.PASTE_WAIT_SECONDS", 0.5)
    _prepare(game_client, game, [_row(1)])
    _put(game_client)
    _start(game_client)
    body = _wait_end(game_client)
    assert body["status"]["probed"] == 1 and body["status"]["errors"] == 0, body["status"]
    lines = [e["msg"] for e in game_client.app.state.bot.logs(200) if "durées de" in e["msg"]]
    assert "collage sans effet" in lines[0] and "frappe adresse" in lines[0], lines


def test_the_number_of_targets_counts_reports_and_a_second_session_goes_on_with_the_next_ones(game_client, game):
    _prepare(game_client, game, [_row(n) for n in range(1, 7)])
    _put(game_client, count=2)
    _start(game_client)
    assert _wait_end(game_client)["status"]["probed"] == 2
    _start(game_client)
    _wait_end(game_client)
    assert [a["planet"] for a in _of(game, "drone")] == [f"Errant-{n} 1" for n in range(1, 5)]  # 1-2 puis 3-4 : jamais les mêmes
    _start(game_client)
    _wait_end(game_client)
    assert [a["planet"] for a in _of(game, "drone")] == [f"Errant-{n} 1" for n in range(1, 7)]  # puis 5-6 : tout le classement, une seule fois
    assert game_client.post("/api/errants/probe/start", json={"reuse": False}).status_code == 409  # plus rien de neuf à sonder


def test_everything_probed_is_refused_unless_the_user_asks_to_probe_again(game_client, game):
    _prepare(game_client, game, [_row(1), _row(2)])
    _put(game_client, count=5)
    _start(game_client)
    _wait_end(game_client)
    refused = game_client.post("/api/errants/probe/start", json={"reuse": False})
    assert refused.status_code == 409 and "depuis moins de 24 h" in refused.json()["detail"] and "Reprendre aussi" in refused.json()["detail"]
    assert _start(game_client, reuse=True)["status"]["reuse"] is True
    _wait_end(game_client)
    assert len(_of(game, "drone")) == 4


def test_a_session_needs_a_planet_a_minimum_and_a_ranking(game_client, game):
    _scan(game_client)
    game_client.app.state.bot.errant_probe.entries = lambda planet: []
    assert "planète de départ" in game_client.post("/api/errants/probe/start").json()["detail"]
    _put(game_client, minimums={"Fer": 0, "Cristal": 0, "Éther": 0})
    assert "au moins un minimum" in game_client.post("/api/errants/probe/start").json()["detail"]
    _put(game_client)
    assert "scan des Errants" in game_client.post("/api/errants/probe/start").json()["detail"]


def test_the_settings_are_checked_by_the_api(game_client, game):
    _scan(game_client)
    assert game_client.put("/api/errants/probe", json={**SETTINGS, "method": "flotte"}).status_code == 422
    assert game_client.put("/api/errants/probe", json={**SETTINGS, "planet": "Inconnue"}).status_code == 422
    assert _put(game_client, method="sonde")["settings"]["method"] == "sonde"


def test_a_probe_session_launches_every_sonde_then_reads_the_reports_in_the_mailbox(game_client, game):
    rows = [_row(1, spy={"Fer": 9_000_000, "Cristal": 2, "Éther": 3}), _row(2), _row(3, sonde_off=True), _row(4, closed=True, sonde_delay=2)]
    _prepare(game_client, game, rows)
    _put(game_client, method="sonde")
    _start(game_client)
    body = _wait_end(game_client)
    status = body["status"]
    assert status["message"] == "terminé", status
    assert [a["planet"] for a in _of(game, "sonde")] == ["Errant-1 1", "Errant-2 1", "Errant-4 1"] and _of(game, "drone") == []
    assert (status["probed"], status["over"], status["skipped"], status["errors"]) == (3, 1, 1, 0)  # Errant-3 grisé ; piliers fermés ne gênent pas la Sonde
    assert [r["name"] for r in body["retained"]] == ["Errant-1"] and body["retained"][0]["method"] == "sonde"
    assert body["retained"][0]["report_at"].count("/") == 2  # date complète du rapport
    assert _of(game, "spy_delete") == []


def test_repeated_refusals_stop_the_session(game_client, game):
    _prepare(game_client, game, [_row(n, refuse="Impossible d'envoyer le drone : drones insuffisants.") for n in range(1, 6)])
    _put(game_client)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert status["message"].startswith("interrompu") and "refus de suite" in status["message"]
    assert len(_of(game, "drone")) == 3 and status["errors"] == 3


def test_a_session_can_be_stopped(game_client, game):
    _prepare(game_client, game, [_row(n) for n in range(1, 30)])
    _put(game_client)
    _start(game_client)
    game_client.post("/api/errants/probe/stop")
    status = _wait_end(game_client)["status"]
    assert "arrêté par l'utilisateur" in status["message"] and len(_of(game, "drone")) < 29


def test_a_second_launch_is_refused_while_one_runs(game_client, game):
    _prepare(game_client, game, [_row(n) for n in range(1, 8)])
    _put(game_client)
    _start(game_client)
    again = game_client.post("/api/errants/probe/start")
    assert again.status_code == 409 and "déjà" in again.json()["detail"]
    _wait_end(game_client)


# ------------------------------------------------------------------ marque « attaqué » (GRAZI-175)
def test_an_errant_can_be_marked_as_attacked_and_the_mark_is_kept(tmp_path):
    store = ProbeStore(str(tmp_path))
    store.record("M69 01 10", _entry(1), "done", "pilier", {"Fer": 5_000_000, "Cristal": 1, "Éther": 1}, True, "")
    store.record("M69 03 10", _entry(3), "closed", "pilier")
    assert store.set_attacked("M69 01 10", True) is True
    assert store.set_attacked("M69 03 10", True) is False  # jamais sondée avec succès : rien à barrer
    assert store.set_attacked("inconnue", True) is False
    assert ProbeStore(str(tmp_path)).retained()[0]["attacked"] is True  # retrouvée après redémarrage
    store.set_attacked("M69 01 10", False)
    assert store.retained()[0]["attacked"] is False


def test_a_new_probe_clears_the_attacked_mark(tmp_path):
    store = ProbeStore(str(tmp_path))
    store.record("M69 01 10", _entry(1), "done", "pilier", {"Fer": 5_000_000, "Cristal": 1, "Éther": 1}, True, "")
    store.set_attacked("M69 01 10", True)
    store.record("M69 01 10", _entry(1), "done", "pilier", {"Fer": 6_000_000, "Cristal": 1, "Éther": 1}, True, "")
    assert not store.retained()[0].get("attacked")


def test_the_attacked_route_marks_a_line_and_refuses_an_unknown_one(game_client, game):
    _prepare(game_client, game, [_row(n, spy={"Fer": 5_000_000, "Cristal": 10, "Éther": 10}) for n in range(1, 4)])
    _put(game_client)
    _start(game_client)
    _wait_end(game_client)
    retained = game_client.get("/api/errants/probe").json()["retained"]
    assert retained
    res = game_client.post("/api/errants/probe/attacked", json={"address": retained[0]["address"], "attacked": True})
    assert res.status_code == 200 and res.json()["retained"][0]["attacked"] is True
    assert game_client.post("/api/errants/probe/attacked", json={"address": "M00 00 00", "attacked": True}).status_code == 404


def test_an_unchecked_faction_gets_neither_drone_nor_probe_and_the_count_ignores_it(game_client, game):
    rows = [_row(1, faction="noctes"), _row(2, faction="veyrs"), _row(3, faction="haldens"), _row(4, faction="veyrs")]
    _prepare(game_client, game, rows)
    assert _put(game_client, factions=["veyrs", "haldens"])["settings"]["factions"] == ["veyrs", "haldens"]
    assert game_client.put("/api/errants/probe", json={**SETTINGS, "factions": []}).status_code == 422
    assert game_client.get("/api/errants/probe").json()["counts"]["in_factions"] == 3
    _start(game_client)
    body = _wait_end(game_client)
    assert body["status"]["message"] == "terminé", body["status"]
    assert [a["planet"] for a in _of(game, "drone")] == ["Errant-2 1", "Errant-3 1", "Errant-4 1"]  # Errant-1 (Noctes) : aucun Drone
    assert body["counts"]["probed"] == 3


def test_a_session_is_refused_when_no_errant_has_a_checked_faction(game_client, game):
    _prepare(game_client, game, [_row(1, faction="noctes"), _row(2, faction="noctes")])
    _put(game_client, factions=["haldens"])
    refused = game_client.post("/api/errants/probe/start")
    assert refused.status_code == 409 and "faction cochée" in refused.json()["detail"]
    assert _of(game, "drone") == []


# ------------------------------------------------------------------ GRAZI-211 : ne pas lancer plus de Drones / de Sondes qu'il n'y en a
def _stock(monkeypatch, reads: list[dict]) -> list[str]:
    """Remplace la lecture d'Opérations › Piliers (le faux jeu n'a ni Drone ni Sonde en stock) : chaque lecture rend la suivante de `reads`."""
    from app.probe_capacity import ProbeCapacity

    asked: list[str] = []

    async def read(self, planet, method):
        asked.append(method)
        return reads.pop(0) if len(reads) > 1 else reads[0]

    monkeypatch.setattr(ProbeCapacity, "_read_capacity", read)
    return asked


def test_a_pillar_session_never_launches_more_drones_than_the_stock(game_client, game, monkeypatch):
    asked = _stock(monkeypatch, [{"stock": 2, "room": None}])
    _prepare(game_client, game, [_row(n) for n in range(1, 6)])
    _put(game_client)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert len(_of(game, "drone")) == 2 and status["probed"] == 2, status
    assert status["message"].startswith("terminé : plus de Drone sur "), status
    logs = [e["msg"] for e in game_client.app.state.bot.logs(300)]
    assert any("2 Drone(s) en stock" in m for m in logs) and asked == ["pilier"]


def test_a_session_with_no_drone_at_all_does_not_start_clicking(game_client, game, monkeypatch):
    _stock(monkeypatch, [{"stock": 0, "room": None}])
    _prepare(game_client, game, [_row(1)])
    _put(game_client)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert status["message"].startswith("arrêté (aucun Drone sur ") and "stock lu : 0" in status["message"], status
    assert _of(game, "drone") == []


def test_an_unreadable_stock_does_not_stop_the_session(game_client, game):
    _prepare(game_client, game, [_row(1), _row(2)])  # le faux jeu n'affiche pas de ligne « Drone Terrestre »
    _put(game_client)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert status["message"] == "terminé" and len(_of(game, "drone")) == 2, status
    assert any("séance sans limite de stock" in e["msg"] for e in game_client.app.state.bot.logs(300))


def test_sondes_go_in_lots_no_bigger_than_the_free_mission_places_and_the_stock(game_client, game, monkeypatch):
    asked = _stock(monkeypatch, [{"stock": 3, "room": 2}, {"stock": 1, "room": 5}])  # 2 places au départ ; après le lot, 1 Sonde et 5 places
    _prepare(game_client, game, [_row(n) for n in range(1, 6)])
    _put(game_client, method="sonde")
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert [a["planet"] for a in _of(game, "sonde")] == ["Errant-1 1", "Errant-2 1", "Errant-3 1"], status
    assert status["message"].startswith("terminé : plus de Sonde sur "), status
    assert asked == ["sonde", "sonde"]  # une lecture au départ, une après le premier lot


# ------------------------------------------------------------------ remise à zéro (GRAZI-219)
def test_clearing_forgets_the_probed_planets_and_the_retained_list_but_keeps_settings_and_sessions(tmp_path):
    store = ProbeStore(str(tmp_path))
    store.replace_settings(SETTINGS)
    store.record("M69 01 10", _entry(1), "done", "pilier", {"Fer": 5_000_000, "Cristal": 1, "Éther": 1}, True, "")
    store.record("M69 02 10", _entry(2), "closed", "pilier")
    store.add_session({"started": "10:00"})
    assert store.clear_probed() == 2
    assert store.records() == {} and store.retained() == [] and store.clear_probed() == 0
    again = ProbeStore(str(tmp_path))  # l'oubli survit à un redémarrage
    assert again.records() == {} and again.settings() == SETTINGS and again.sessions() == [{"started": "10:00"}]
    entries = [_entry(1), _entry(2)]
    assert [e["name"] for e in pick_targets(entries, again.records(), "pilier", 24, NOW)] == ["Errant-1", "Errant-2"]  # de nouveau sondables


def test_clear_list_hides_the_retained_errants_but_keeps_the_memory_and_clear_memory_keeps_the_list(tmp_path):
    """GRAZI-264 : les deux gestes sont indépendants ; une fiche à la fois cachée et oubliée disparaît."""
    store = ProbeStore(str(tmp_path))
    store.replace_settings(SETTINGS)
    store.record("M69 01 10", _entry(1), "done", "pilier", {"Fer": 5_000_000, "Cristal": 1, "Éther": 1}, True, "")
    store.record("M69 02 10", _entry(2), "closed", "pilier")
    entries = [_entry(1), _entry(2)]
    assert store.clear_list() == 1 and store.retained() == []
    assert pick_targets(entries, store.records(), "pilier", 24, NOW) == []  # la mémoire reste : rien n'est resondé
    assert store.clear_memory() == 2 and store.records() == {}  # cachée + oubliée : fiche supprimée
    other = ProbeStore(None)
    other.replace_settings(SETTINGS)
    other.record("M69 01 10", _entry(1), "done", "pilier", {"Fer": 5_000_000, "Cristal": 1, "Éther": 1}, True, "")
    other.record("M69 02 10", _entry(2), "closed", "pilier")
    assert other.clear_memory() == 2
    assert [r["name"] for r in other.retained()] == ["Errant-1"]  # la liste reste affichée
    assert [e["name"] for e in pick_targets(entries, other.records(), "pilier", 24, NOW)] == ["Errant-1", "Errant-2"]  # mais tout est sondable


def test_the_two_clear_buttons_are_independent(game_client, game):
    _prepare(game_client, game, [_row(1, spy={"Fer": 5_000_000, "Cristal": 1, "Éther": 1}), _row(2)])
    _put(game_client)
    _start(game_client)
    body = _wait_end(game_client)
    assert body["counts"]["probed"] == 2 and len(body["retained"]) == 1
    cleared = game_client.post("/api/errants/probe/clear-list").json()
    assert cleared["retained"] == [] and cleared["counts"]["probed"] == 2 and len(cleared["sessions"]) == 1
    assert game_client.get("/api/errants/probe").json()["counts"]["available"] == 0  # la mémoire est gardée : rien à resonder
    assert game_client.post("/api/errants/probe/start", json={}).status_code == 409
    assert len(_of(game, "drone")) == 2
    forgotten = game_client.post("/api/errants/probe/clear-memory").json()
    assert forgotten["counts"]["probed"] == 0 and forgotten["counts"]["available"] == 2
    _start(game_client)
    _wait_end(game_client)
    assert len(_of(game, "drone")) == 4


def test_the_reset_button_empties_the_list_and_lets_the_same_errants_be_probed_again(game_client, game):
    _prepare(game_client, game, [_row(1, spy={"Fer": 5_000_000, "Cristal": 1, "Éther": 1}), _row(2)])
    _put(game_client)
    _start(game_client)
    body = _wait_end(game_client)
    assert body["counts"]["probed"] == 2 and len(body["retained"]) == 1
    reset = game_client.post("/api/errants/probe/reset")
    assert reset.status_code == 200, reset.text
    after = reset.json()
    assert (after["counts"]["probed"], after["retained"], after["settings"]) == (0, [], body["settings"])
    assert len(after["sessions"]) == 1  # l'historique des séances reste
    _start(game_client)  # sans « reprendre aussi » : les mêmes Errants repartent puisque la mémoire est vide
    _wait_end(game_client)
    assert len(_of(game, "drone")) == 4


def test_the_reset_button_is_refused_while_a_session_runs(game_client, game):
    _prepare(game_client, game, [_row(n) for n in range(1, 4)])
    _put(game_client)
    _start(game_client)
    refused = game_client.post("/api/errants/probe/reset")
    assert refused.status_code == 409 and "en cours" in refused.json()["detail"]
    for path in ("clear-list", "clear-memory"):  # GRAZI-264
        assert game_client.post(f"/api/errants/probe/{path}").status_code == 409
    _wait_end(game_client)


def test_completed_sessions_label_their_own_retained_reports(game_client, game):
    _prepare(game_client, game, [_row(n) for n in range(1, 5)])
    _put(game_client, count=2, minimums={"Fer": 1})
    for _ in range(2):
        _start(game_client)
        body = _wait_end(game_client)
    assert len(body["retained"]) == 4
    for session in body["sessions"]:
        reports = [r for r in body["retained"] if r["session_id"] == session["session_id"]]
        assert len(reports) == 2
        assert all(r["session_label"] == f"session {EGIDE} - {session['started'][:5]}" for r in reports)


def test_sonde_missing_report_does_not_block_next_batch(game_client, game, monkeypatch) -> None:
    """Le premier rapport devient lisible au lot suivant, le deuxième manque encore à la fin."""
    asked = _stock(monkeypatch, [{"stock": 4, "room": 2}])
    monkeypatch.setattr(errant_probe, "FINAL_WAIT_SECONDS", 0)
    take = errant_probe.ProbeCampaign._take
    attempts = []

    async def delayed(self, target: dict, launched: datetime, rows: list[dict], settings: dict) -> bool:
        if target["name"] == "Errant-1":
            attempts.append(self.status()["sent"])
            if len(attempts) == 1:
                return False
        return await take(self, target, launched, rows, settings)

    monkeypatch.setattr(errant_probe.ProbeCampaign, "_take", delayed)
    _prepare(game_client, game, [_row(1), _row(2, sonde_delay=3600), _row(3), _row(4), _row(5)])
    _put(game_client, method="sonde", count=4)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert attempts == [2, 4], status
    assert asked == ["sonde", "sonde"]
    assert [a["planet"] for a in _of(game, "sonde")] == [f"Errant-{n} 1" for n in range(1, 5)]
    assert status["probed"] == 3 and status["errors"] == 1 and status["message"] == "terminé", status
    assert game_client.get("/api/errants/probe").json()["counts"]["available"] == 2


def test_sonde_100_targets_share_one_final_wait(monkeypatch) -> None:
    """Même sans aucun rapport, les dix lots partagent une seule minute d'attente."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    bot = SimpleNamespace(_settings=SimpleNamespace(human_mode=False), log=Mock())
    campaign = errant_probe.ProbeCampaign(bot, ProbeStore(None))
    elapsed = 0.0
    reads = []

    async def advance(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    async def launch(target: dict, settings: dict) -> None:
        campaign._batch.append((target, NOW))
        campaign._status["sent"] += 1

    async def missing(pending: list, settings: dict, *, history: bool = False) -> list:
        assert history == (len(reads) == 9)
        reads.append((len(pending), elapsed))
        return pending

    monkeypatch.setattr(errant_probe, "time", SimpleNamespace(monotonic=lambda: elapsed))
    monkeypatch.setattr(errant_probe, "asyncio", SimpleNamespace(sleep=advance))
    for method in ("_guard", "_open_start", "_check_capacity", "_refresh_capacity"):
        monkeypatch.setattr(campaign, method, AsyncMock())
    monkeypatch.setattr(campaign, "_one", launch)
    monkeypatch.setattr(campaign, "_late_fuel_warning", AsyncMock(return_value=False))
    monkeypatch.setattr(campaign, "_read_mail", missing)
    settings = {**SETTINGS, "method": "sonde", "count": 100}
    asyncio.run(campaign._session(settings, [_entry(n) for n in range(1, 101)]))
    assert reads[:10] == [(n, 0) for n in range(10, 101, 10)]
    assert reads[-1] == (100, 60)
    assert campaign.status()["errors"] == campaign.status()["sent"] == 100


@pytest.mark.parametrize("prior", [0, 1])
def test_sonde_stops_on_first_fuel_warning(game_client, game, monkeypatch, prior: int) -> None:
    _stock(monkeypatch, [{"stock": 10, "room": 10}])
    rows = [_row(1)] if prior else []
    rows.extend([_row(2, refuse="Envoi impossible : carburant insuffisant."), _row(3)])
    _prepare(game_client, game, rows)
    _put(game_client, method="sonde", count=100)
    _start(game_client)
    body = _wait_end(game_client)
    status = body["status"]
    assert [a["planet"] for a in _of(game, "sonde")] == [r["planet"] for r in rows[:-1]]
    assert status["sent"] == status["probed"] == prior
    assert status["errors"] == 0 and body["counts"]["available"] == 2
    assert status["message"] == body["sessions"][0]["message"] == "arrêté (carburant insuffisant)"
    assert any("carburant insuffisant" in e["msg"] for e in game_client.app.state.bot.logs(300))


def test_sonde_late_fuel_warning_stops_before_next_click(game_client, game, monkeypatch) -> None:
    import asyncio

    async def pause(_settings) -> None:
        await asyncio.sleep(0.5)

    # La réponse du faux jeu arrive après la fenêtre de contrôle du clic.
    monkeypatch.setattr(errant_probe, "ACK_SECONDS", 0)
    monkeypatch.setattr(errant_probe.human, "think", pause)
    _stock(monkeypatch, [{"stock": 10, "room": 10}])
    _prepare(game_client, game, [_row(1, refuse="Envoi impossible : carburant insuffisant."), _row(2)])
    _put(game_client, method="sonde")
    _start(game_client)
    body = _wait_end(game_client)
    assert len(_of(game, "sonde")) == 1
    assert body["status"]["sent"] == body["status"]["errors"] == 0
    assert body["sessions"][0]["message"] == "arrêté (carburant insuffisant)"


def test_sonde_final_check_loads_older_pages_without_retrying_refusals(game_client, game, monkeypatch) -> None:
    game.reset(mail_limit=1, mail_delay_ms=850)
    _stock(monkeypatch, [{"stock": 10, "room": 10}])
    monkeypatch.setattr(errant_probe, "FINAL_WAIT_SECONDS", 0)
    _prepare(game_client, game, [_row(1), _row(2, refuse="Impossible de lancer la sonde."), _row(3), _row(4)])
    _put(game_client, method="sonde", count=4)
    _start(game_client)
    status = _wait_end(game_client)["status"]
    assert status["sent"] == status["probed"] == 3 and status["errors"] == 1, status
    logs = [e["msg"] for e in game_client.app.state.bot.logs(300)]
    assert any("contrôle final de 3 envoi(s), 3 messages consultés dont 2 supplémentaires" in m for m in logs)
    assert not any("pas de rapport reçu" in m for m in logs)
    assert len(_of(game, "sonde")) == 4 and not _of(game, "spy_delete")

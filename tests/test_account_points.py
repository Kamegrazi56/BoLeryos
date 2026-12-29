"""Points du compte (GRAZI-267) : lecture de la page « Vue d'ensemble », historique d'un relevé par jour, relevé au démarrage."""

import json
import time

import pytest

from app import account_points
from app.account_points import PointsStore, day_of, parse_number, parse_overview, parse_rank
from app.planets import GameUiError

NNBSP = " "  # espace fine insécable : séparateur de milliers du jeu
DAY = 86400.0
T0 = 1_797_000_000.0  # un midi quelconque de décembre 2026


# ------------------------------------------------------------------------------ analyse du texte
def test_numbers_are_read_whatever_the_space_between_thousands():
    assert parse_number(f"981{NNBSP}686{NNBSP}996") == 981686996
    assert parse_number("1 234 567") == 1234567
    assert parse_number("0") == 0
    assert parse_number("") is None and parse_number(None) is None and parse_number("n/a") is None


def test_the_rank_is_read_as_rank_and_player_count():
    assert parse_rank("31 / 886") == (31, 886)
    assert parse_rank(f"1{NNBSP}024 / 12{NNBSP}345") == (1024, 12345)
    assert parse_rank("16") == (16, None)  # Kael (13/12) : la carte « Classement » n'affiche que le rang
    assert parse_rank(f"1{NNBSP}024") == (1024, None)
    assert parse_rank("— / —") is None and parse_rank("0") is None and parse_rank("31 / ") is None and parse_rank(None) is None


def test_an_overview_without_points_is_an_error_but_a_missing_rank_is_not():
    assert parse_overview({"points": "1 200", "rank": "31 / 886"}) == {"points": 1200, "rank": 31, "players": 886}
    assert parse_overview({"points": "838 132", "rank": "16"}) == {"points": 838132, "rank": 16, "players": None}
    assert parse_overview({"points": "1 200", "rank": None}) == {"points": 1200, "rank": None, "players": None}
    for raw in (None, {}, {"points": None, "rank": "31 / 886"}, {"points": "—", "rank": "31 / 886"}):
        with pytest.raises(GameUiError):
            parse_overview(raw)


# ------------------------------------------------------------------------------ historique
def _reading(points, rank=31):
    return {"points": points, "rank": rank, "players": 886}


def test_one_entry_per_day_the_last_reading_of_the_day_wins():
    store = PointsStore(None)
    store.record(_reading(100), now=T0)
    store.record(_reading(150), now=T0 + 3600)  # même jour : remplace
    store.record(_reading(300), now=T0 + DAY)
    days = store.get()["days"]
    assert [d["points"] for d in days] == [150, 300]
    assert days[0]["date"] == day_of(T0) and days[1]["date"] == day_of(T0 + DAY)
    assert store.get()["last"]["points"] == 300 and store.last_day() == day_of(T0 + DAY)


def test_the_day_is_the_french_day():
    midnight_paris = 1_797_030_000.0  # 2026-12-12 00:00 à Paris (UTC+1)
    assert day_of(midnight_paris - 60) != day_of(midnight_paris)


def test_the_history_survives_a_restart(tmp_path):
    store = PointsStore(str(tmp_path))
    store.record(_reading(100), now=T0)
    store.record({**_reading(250, rank=None), "leader_points": 500}, now=T0 + DAY)
    again = PointsStore(str(tmp_path))
    assert [(d["points"], d["rank"]) for d in again.get()["days"]] == [(100, 31), (250, None)]
    assert [d["leader_points"] for d in again.get()["days"]] == [None, 500]
    assert again.persistent


def test_a_damaged_file_gives_an_empty_history_and_bad_lines_are_dropped(tmp_path):
    (tmp_path / account_points.FILE_NAME).write_text("pas du json", encoding="utf8")
    assert PointsStore(str(tmp_path)).get()["days"] == []
    good = {"date": "2026-12-01", "points": 5, "rank": 2, "players": 9, "read_at": 1.0}
    (tmp_path / account_points.FILE_NAME).write_text(json.dumps({"days": [good, {"date": "x"}, "oups", {"date": "2026-12-02", "points": True}]}), encoding="utf8")
    days = PointsStore(str(tmp_path)).get()["days"]
    assert [d["date"] for d in days] == ["2026-12-01"]
    assert days[0]["leader_points"] is None  # ancien fichier, sans classement général


def test_the_history_is_capped(monkeypatch):
    monkeypatch.setattr(account_points, "MAX_DAYS", 3)
    store = PointsStore(None)
    for i in range(5):
        store.record(_reading(i), now=T0 + i * DAY)
    assert [d["points"] for d in store.get()["days"]] == [2, 3, 4]


# ------------------------------------------------------------------------------ relevé sur le (faux) jeu
def _bot(client):
    return client.app.state.bot


def _refresh(client):
    res = client.post("/api/points/refresh")
    assert res.status_code == 200, res.text
    return res.json()


def test_the_bot_reads_points_and_rank_from_the_overview_page(game_client, game):
    game.set_account(points=1_234_567, rank=31, players=886)
    data = _refresh(game_client)
    assert data["error"] == "" and len(data["days"]) == 1
    last = data["last"]
    assert (last["points"], last["rank"], last["players"]) == (1234567, 31, 886) and last["date"] == day_of(time.time())
    assert last["leader_points"] == 9_876_543
    assert game_client.get("/api/points").json()["last"] == last
    assert [a for a in game.actions() if a["kind"] != "view"] == []  # lecture seule : aucune action sur le jeu
    assert any("Points du compte relevés (manuel)" in e["msg"] for e in _bot(game_client).events(10))


def test_the_rank_alone_is_read_as_kael_shows_it(game_client, game):
    game.set_account(points=838_132, rank=16, players=None)
    last = _refresh(game_client)["last"]
    assert (last["points"], last["rank"], last["players"]) == (838132, 16, None)
    assert any("classement 16." in e["msg"] for e in _bot(game_client).events(10))


def test_a_second_reading_the_same_day_replaces_the_first(game_client, game):
    _refresh(game_client)
    game.set_account(points=1_300_000, rank=29, leader_points=10_000_000)
    data = _refresh(game_client)
    assert len(data["days"]) == 1 and data["last"]["points"] == 1300000 and data["last"]["rank"] == 29
    assert data["last"]["leader_points"] == 10_000_000


def test_the_leader_is_on_the_first_page_even_if_the_account_is_not(game_client, game):
    game.set_account(rank=77, players=None, leader_points=9_931_357_123)
    last = _refresh(game_client)["last"]
    assert last["rank"] == 77 and last["leader_points"] == 9_931_357_123
    assert [a for a in game.actions() if a["kind"] != "view"] == []


def test_no_extra_navigation_when_the_account_leads(game_client, game):
    game.set_account(rank=1, points=2_000_000)
    last = _refresh(game_client)["last"]
    assert last["leader_points"] == last["points"] == 2_000_000
    assert _bot(game_client)._page.url.endswith("/overview")


def test_manual_takeover_prevents_changing_the_ranking_page(game_client, game, monkeypatch):
    game.set_account(rank=77)
    bot = _bot(game_client)
    evaluate = bot._page.evaluate

    async def take_over(expression: str, *args, **kwargs):
        result = await evaluate(expression, *args, **kwargs)
        if expression == account_points.READ_LEADER_JS and result:
            bot._manual = True
        return result

    monkeypatch.setattr(bot._page, "evaluate", take_over)
    last = _refresh(game_client)["last"]
    assert bot._manual and last["points"] == 1_234_567 and last["leader_points"] is None
    current = game_client.portal.call(evaluate, """document.querySelector('nav [aria-current="page"]').textContent""")
    assert current == "2"


@pytest.mark.parametrize("changes", [
    {"category": "Armées"}, {"first_rank": 2}, {"leader_points": "1,5 M"},
    {"leader_points": None}, {"leader_points": 100},
])
def test_no_unreliable_or_stale_comparison(game_client, game, monkeypatch, changes):
    assert _refresh(game_client)["last"]["leader_points"] == 9_876_543
    monkeypatch.setattr(account_points, "READ_ATTEMPTS", 4)
    monkeypatch.setattr(account_points, "READ_POLL_SECONDS", 0.05)
    game.set_account(points=2_000_000, **changes)
    data = _refresh(game_client)
    assert data["error"] == "" and data["last"]["points"] == 2_000_000
    assert len(data["days"]) == 1 and data["last"]["leader_points"] is None
    assert any("premier indisponibles" in e["msg"] for e in _bot(game_client).events(10))


def test_failed_ranking_navigation_does_not_trigger_a_read_loop(game_client, monkeypatch):
    bot = _bot(game_client)
    visits = []
    goto = bot._page.goto

    async def unavailable(url: str, **kwargs):
        if url.endswith("/ranking"):
            visits.append(url)
            raise TimeoutError("classement indisponible")
        return await goto(url, **kwargs)

    monkeypatch.setattr(bot._page, "goto", unavailable)
    for _ in range(3):
        game_client.portal.call(bot.supervisor._read_points)
    data = bot.account_points.get()
    assert len(visits) == 1
    assert not data["error"] and data["last"]["points"] == 1_234_567 and data["last"]["leader_points"] is None


def test_a_missing_panel_is_reported_and_keeps_the_old_history(game_client, game, monkeypatch):
    monkeypatch.setattr(account_points, "READ_ATTEMPTS", 4)
    _refresh(game_client)
    game.set_account(hidden=True)
    data = _refresh(game_client)
    assert "Relevé impossible" in data["error"] and "points" in data["error"]
    assert len(data["days"]) == 1 and data["last"]["points"] == 1234567  # l'historique d'avant reste
    assert any(e["level"] == "warn" and "Points du compte : relevé impossible" in e["msg"] for e in _bot(game_client).events(10))
    game.set_account(hidden=False)
    assert _refresh(game_client)["error"] == ""  # la raison de l'échec disparaît au relevé suivant


def test_the_reading_is_refused_outside_a_game_page(game_client, game):
    bot = _bot(game_client)
    game_client.portal.call(bot._page.goto, "about:blank")
    data = _refresh(game_client)
    assert data["days"] == [] and "partie" in data["error"]


# ------------------------------------------------------------------------------ au démarrage et chaque jour
def test_points_are_read_at_startup_once_per_connection(game_client, game):
    bot = _bot(game_client)
    runner = bot.supervisor
    assert bot.account_points.get()["days"] == []
    assert game_client.portal.call(runner.ensure_ready) is None
    data = bot.account_points.get()
    assert len(data["days"]) == 1 and data["last"]["points"] == 1234567
    assert data["last"]["leader_points"] == 9_876_543
    assert any("Points du compte relevés (démarrage)" in e["msg"] for e in bot.events(40))
    read_at = data["last"]["read_at"]
    game_client.portal.call(runner.ensure_ready)
    assert bot.account_points.get()["last"]["read_at"] == read_at  # pas de second relevé pour la même connexion
    assert [a for a in game.actions() if a["kind"] != "view"] == []


def test_a_new_connection_reads_again(game_client, game):
    bot = _bot(game_client)
    runner = bot.supervisor
    game_client.portal.call(runner.ensure_ready)
    first = bot.account_points.get()["last"]["read_at"]
    game.set_account(points=1_500_000)
    runner._points_done_session = False  # nouvelle connexion
    game_client.portal.call(runner.ensure_ready)
    last = bot.account_points.get()["last"]
    assert last["points"] == 1500000 and last["read_at"] > first and len(bot.account_points.get()["days"]) == 1


def test_a_new_day_while_connected_adds_a_point_to_the_curve(game_client, game, monkeypatch):
    bot = _bot(game_client)
    runner = bot.supervisor
    game_client.portal.call(runner.ensure_ready)
    # Le jour a changé sans que le bot se reconnecte : le dernier relevé date d'hier.
    bot.account_points._days[-1]["date"] = day_of(time.time() - DAY)
    game.set_account(points=1_400_000, leader_points=10_010_000)
    game_client.portal.call(runner.ensure_ready)
    days = bot.account_points.get()["days"]
    assert [d["points"] for d in days] == [1234567, 1400000]
    assert [d["leader_points"] for d in days] == [9_876_543, 10_010_000]
    assert any("Points du compte relevés (nouveau jour)" in e["msg"] for e in bot.events(40))


def test_a_failed_startup_read_is_retried_a_limited_number_of_times(game_client, game, monkeypatch):
    monkeypatch.setattr(account_points, "READ_ATTEMPTS", 2)
    bot = _bot(game_client)
    runner = bot.supervisor
    game.set_account(hidden=True)
    for _ in range(6):
        game_client.portal.call(runner.ensure_ready)
    assert not runner._points_done_session and runner._points_attempts == 3  # pas d'acharnement
    assert bot.account_points.get()["days"] == []

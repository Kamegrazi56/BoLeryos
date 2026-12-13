"""Accueil : carte « Points du compte » avec la courbe jour par jour (GRAZI-267), dans un vrai navigateur."""

import time

from tests.test_ui_pages import ui  # noqa: F401 — fixture : application réelle, bot connecté sur le faux jeu, navigateur

DAY = 86400.0


def _seed(app, points: list[int]) -> None:
    """Un relevé par jour, le dernier étant celui d'aujourd'hui."""
    store = app.state.bot.account_points
    now = time.time()
    for i, value in enumerate(points):
        store.record({"points": value, "rank": 40 - i, "players": 886}, now=now - (len(points) - 1 - i) * DAY)


def _home(page):
    page.goto(page.base + "/")
    page.wait_for_selector("#points-title")


def test_home_without_any_reading_says_when_the_first_one_happens(ui):  # noqa: F811
    page, errors, _ = ui
    _home(page)
    page.wait_for_function("document.querySelector('#points-chart').textContent.includes('Aucun relevé')", timeout=5000)
    assert "au démarrage" in page.text_content("#points-chart")
    assert page.locator("#points-chart svg").count() == 0 and page.locator("#points-read").is_enabled()
    assert errors == []


def test_home_draws_one_point_per_day_and_the_gap_with_the_day_before(ui):  # noqa: F811
    page, errors, app = ui
    _seed(app, [1_000_000, 1_020_000, 1_015_000, 1_050_000])
    _home(page)
    page.wait_for_selector("#points-chart svg.points-svg")
    assert page.locator("#points-chart circle").count() == 4
    assert len(page.get_attribute("#points-chart polyline", "points").split()) == 4
    summary = page.text_content("#points-summary")
    assert "1 050 000" in summary.replace(" ", " ").replace(" ", " ")  # dernier relevé
    assert "35" in summary and "depuis le" in summary  # +35 000 depuis la veille
    assert "Classement : 37 / 886" in summary.replace(" ", " ").replace(" ", " ")
    assert page.locator("#points-summary .points-up").count() == 1
    assert "4 jours relevés" in page.text_content("#points-hint")
    assert errors == []


def test_home_with_a_single_day_shows_a_dot_and_explains_the_curve_comes_tomorrow(ui):  # noqa: F811
    page, errors, app = ui
    _seed(app, [1_234_567])
    _home(page)
    page.wait_for_selector("#points-chart circle")
    assert page.locator("#points-chart circle").count() == 1 and page.locator("#points-chart polyline").count() == 0
    assert "dès le lendemain" in page.text_content("#points-hint")
    assert errors == []


def test_the_read_now_button_reads_the_overview_page_and_draws_the_curve(ui, game):  # noqa: F811
    page, errors, app = ui
    game.set_account(points=2_468_000, rank=12, players=900)
    _home(page)
    page.click("#points-read")
    page.wait_for_selector("#points-chart circle", timeout=15000)
    summary = page.text_content("#points-summary").replace(" ", " ").replace(" ", " ")
    assert "2 468 000" in summary and "12 / 900" in summary
    assert app.state.bot.account_points.get()["last"]["points"] == 2468000
    assert [a for a in game.actions() if a["kind"] != "view"] == []  # lecture seule
    assert errors == []


def test_the_rank_alone_is_shown_without_a_player_count(ui, game):  # noqa: F811
    page, errors, app = ui
    game.set_account(points=838_132, rank=16, players=None)
    _home(page)
    page.click("#points-read")
    page.wait_for_selector("#points-chart circle", timeout=15000)
    summary = page.text_content("#points-summary").replace("\u202f", " ").replace("\u00a0", " ")
    assert "838 132" in summary and "Classement : 16" in summary and "/" not in summary
    assert errors == []


def test_a_failed_reading_keeps_the_curve_and_shows_the_reason(ui, game, monkeypatch):  # noqa: F811
    from app import account_points

    monkeypatch.setattr(account_points, "READ_ATTEMPTS", 3)
    page, errors, app = ui
    _seed(app, [100, 200])
    game.set_account(hidden=True)
    _home(page)
    page.click("#points-read")
    page.wait_for_function("document.querySelector('#points-msg').textContent.includes('impossible')", timeout=15000)
    assert page.locator("#points-chart circle").count() == 2  # la courbe d'avant reste
    assert errors == []

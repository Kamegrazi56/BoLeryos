"""Captures d'écran des erreurs (GRAZI-211) avec un vrai Chromium sur le faux jeu : l'image est un vrai JPEG, et la page Suivi l'affiche."""

import time

from app.captures import ErrorCaptures
from tests.test_ui_pages import ui  # noqa: F401 — fixture : application servie + navigateur


def _wait_for_capture(bot, seconds: float = 10.0) -> list[dict]:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if bot.captures.entries():
            break
        time.sleep(0.1)
    return bot.captures.entries()


def test_a_real_warning_keeps_a_real_jpeg_and_the_follow_up_page_shows_it(ui, tmp_path):  # noqa: F811
    page, errors, app = ui
    bot = app.state.bot
    bot.captures = ErrorCaptures(str(tmp_path))
    page.goto(page.base + "/suivi")
    page.wait_for_function("document.querySelector('#captures').textContent.includes('Aucune capture')", timeout=10000)
    # GRAZI-277 : la section est repliée au départ (titre + bouton), le bouton la déplie puis la replie.
    assert not page.is_visible("#captures-body") and page.get_attribute("#captures-toggle", "aria-expanded") == "false"
    page.click("#captures-toggle")
    assert page.is_visible("#captures-body") and page.get_attribute("#captures-toggle", "aria-expanded") == "true"
    assert page.inner_text("#captures-toggle") == "Replier"

    loop = bot._page._loop  # la boucle du serveur, où vit le bot (celle de Playwright)
    loop.call_soon_threadsafe(bot.log, "Sondage des Errants : la page Galaxie ne s'affiche pas.", "warn", True)

    [entry] = _wait_for_capture(bot)
    assert entry["level"] == "warn" and "Galaxie" in entry["msg"] and "/game/" in entry["page"]
    with open(bot.captures.path(entry["name"]), "rb") as f:
        assert f.read(3) == b"\xff\xd8\xff"  # un vrai JPEG

    page.wait_for_function("document.querySelectorAll('#captures a.capture').length === 1", timeout=10000)
    page.wait_for_function("document.querySelector('#captures img').naturalWidth > 0", timeout=10000)
    assert "la page Galaxie ne s'affiche pas" in page.inner_text("#captures")
    assert page.inner_text("#log") != ""  # le journal reste affiché au-dessus
    page.once("dialog", lambda d: d.accept())
    page.click("#captures-clear")
    page.wait_for_function("document.querySelector('#captures').textContent.includes('Aucune capture')", timeout=10000)
    assert bot.captures.entries() == [] and errors == []


def test_a_long_log_message_stays_beside_its_time_not_under_it(ui):  # noqa: F811
    """GRAZI-277 : un texte long du journal reste dans sa colonne, à droite de l'heure."""
    page, errors, app = ui
    bot = app.state.bot
    page.goto(page.base + "/suivi")
    loop = bot._page._loop
    loop.call_soon_threadsafe(bot.log, "Texte très long " + "mot " * 200, "warn", True)
    page.wait_for_function("document.querySelector('#log .log-line .log-text')", timeout=10000)
    boxes = page.evaluate(
        "(() => { const l = document.querySelector('#log .log-line'); const t = l.querySelector('.ts').getBoundingClientRect();"
        " const m = l.querySelector('.log-text').getBoundingClientRect(); return [t.right, m.left, t.top, m.top, m.height, t.height]; })()")
    ts_right, msg_left, ts_top, msg_top, msg_height, ts_height = boxes
    assert msg_left >= ts_right and abs(msg_top - ts_top) < 2  # à droite de l'heure, sur la même ligne de départ
    assert msg_height > ts_height * 2  # le texte long passe bien à la ligne, mais dans sa colonne
    assert errors == []

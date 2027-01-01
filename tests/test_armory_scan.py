"""Relevé de la tenue portée et enregistrement local sous « Actuel »."""

import pytest
from playwright.async_api import Page as GamePage
from playwright.sync_api import Page, expect

from app.armory import SCAN, outfit_parts
from tests.test_ui_pages import ui  # noqa: F401 — application et navigateur

URL = "/api/tools/armory/scan"
MODULE = """
export const jeu = {getState: () => ({playerState: {
  armory: window.equipment,
  fleets: [{armory: [{model: 0, rank: 1}]}],
}})};
"""
EQUIPPED = [[29, 5], [6, 3], [19, 3], [20, 2], [21, 4], [22, 1]]
OUTFIT = [[1, 3], [3, 3], [3, 2], [3, 4], [3, 1], [4, 5]]


def test_equipment_model_order() -> None:
    for collection in range(5):
        pieces = [[collection * 6 + slot, 5] for slot in reversed(range(6))]
        assert outfit_parts(pieces) == [[collection, 5]] * 6


@pytest.mark.parametrize("data", [
    None, [], {}, [[0, 1], [6, 1]], [[0, 0]], [[0, 6]], [[-1, 1]], [[30, 1]],
    [[0, True]], [[False, 1]], [[2.3, 2]], [[3, "5"]], [[0]], [None], [[0, 1]] * 7,
])
def test_invalid_equipment(data: object) -> None:
    with pytest.raises(ValueError):
        outfit_parts(data)


async def setup_game(page: GamePage) -> None:
    await page.route("**/assets/useGameStore-test.js",
                     lambda route: route.fulfill(content_type="text/javascript", body=MODULE))
    await page.evaluate("async () => { await import('/assets/useGameStore-test.js'); }")


def test_read_equipment_without_game_actions(game_client, game) -> None:
    page = game_client.app.state.bot._page
    address = page.url
    assert game_client.post(URL).status_code == 502
    game_client.portal.call(setup_game, page)

    def equip(items: list) -> None:
        game_client.portal.call(page.evaluate, "v => { window.equipment = v; }", items)

    equip([{"model": m, "rank": r, "other": "privé"} for m, r in EQUIPPED])
    response = game_client.post(URL)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"parts": OUTFIT}
    equip([{"model": 0, "rank": 1}])
    assert game_client.post(URL).json() == {"parts": [[0, 1]] + [[-1, 0]] * 5}
    equip([])
    assert game_client.post(URL).status_code == 409
    equip([{"model": 1, "rank": 1}, {"model": 19, "rank": 4}])
    assert game_client.post(URL).status_code == 502
    assert page.url == address
    assert not [a for a in game.actions() if a["kind"] != "view"]


def test_scan_guards(game_client, monkeypatch) -> None:
    bot = game_client.app.state.bot
    assert game_client.post(URL, headers={"Origin": "https://ailleurs.invalid"}).status_code == 403
    assert game_client.post("/api/i/inconnue/tools/armory/scan").status_code == 404
    game_client.portal.call(bot.work.acquire)
    try:
        assert game_client.post(URL).status_code == 409
    finally:
        game_client.portal.call(bot.work.release)
    monkeypatch.setattr(bot.target(), "_manual", True)
    assert game_client.post(URL).status_code == 409
    monkeypatch.setattr(bot.target(), "_manual", False)
    monkeypatch.setattr(bot.supervisor.prefs, "get", lambda: {"universe": "Kael"})
    assert game_client.post(URL).status_code == 409


def saved(page: Page) -> list:
    return page.evaluate("""() => JSON.parse(localStorage.getItem('boleryos.armurerie.v1.' + Instance.current()))""")


def successive_scans(game_page: GamePage, monkeypatch: pytest.MonkeyPatch) -> None:
    """Installer les pièces du faux jeu dans la boucle du navigateur avant chaque lecture."""
    evaluate = game_page.evaluate
    equipment = [EQUIPPED, [[0, 5]], [], [[6, 2], [12, 1]]]

    async def read(script: str, *args, **kwargs):
        if script == SCAN:
            if equipment[0] is EQUIPPED:
                await setup_game(game_page)
            items = [{"model": model, "rank": rank} for model, rank in equipment.pop(0)]
            await evaluate("items => { window.equipment = items; }", items)
        return await evaluate(script, *args, **kwargs)

    monkeypatch.setattr(game_page, "evaluate", read)


def test_scan_creates_and_updates_current(ui, game, monkeypatch) -> None:
    page, errors, app = ui
    successive_scans(app.state.bot._page, monkeypatch)
    page.goto(page.base + "/outils#armurerie")
    page.locator("#armor-name").fill("Forage")
    page.locator("#armor-save").click()
    initial = saved(page)[0]
    page.get_by_label("Rareté pour Balise").select_option("5")
    page.locator("#armor-name").fill("Brouillon")
    button = page.get_by_role("button", name="Scanner ma tenue")
    info = page.locator("#armor-scan-message")
    button.click()
    expect(info).to_contain_text("créée")
    assert saved(page) == [initial, {"name": "Actuel", "parts": OUTFIT}]
    expect(page.locator("#armor-reference")).to_have_value("saved:actuel")
    expect(page.locator("#armor-name")).to_have_value("Brouillon")
    expect(page.get_by_label("Rareté pour Balise")).to_have_value("5")
    page.reload()
    expect(page.locator("#armor-comparison thead th")).to_have_text(["Bonus", "Forage", "Actuel"])
    page.get_by_role("button", name="Charger Actuel").click()
    page.get_by_role("checkbox", name="Comparer Actuel").uncheck()
    button.click()
    expect(info).to_contain_text("mise à jour")
    expect(page.locator("#armor-count")).to_have_text("1 / 6 pièces")
    expect(page.locator("#armor-comparison thead th")).to_have_text(["Bonus", "Forage", "Actuel"])
    expected = [initial, {"name": "Actuel", "parts": [[0, 5]] + [[-1, 0]] * 5}]
    for msg in ("Aucune pièce", "illisible"):
        button.click()
        expect(info).to_contain_text(msg)
        expect(button).to_be_enabled()
        assert saved(page) == expected
    page.reload()
    expect(page.locator("#armor-saved strong")).to_have_text(["Forage", "Actuel"])
    assert saved(page) == expected
    assert not page.dialogs and not errors
    assert not [a for a in game.actions() if a["kind"] != "view"]


def test_scan_protects_local_changes(ui) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    page.locator("#armor-name").fill("ACTUEL")
    page.locator("#armor-save").click()
    instance = page.evaluate("Instance.current()")
    url = f"**/api/i/{instance}/tools/armory/scan"
    page.route(url, lambda route: route.fulfill(json={"parts": OUTFIT}))
    scan = page.locator("#armor-scan")
    info = page.locator("#armor-scan-message")
    scan.click()
    expect(info).to_contain_text("mise à jour")
    assert saved(page) == [{"name": "Actuel", "parts": OUTFIT}]
    assert not page.dialogs
    page.locator("#armor-save").click()
    assert "Remplacer" in page.dialogs[-1]
    page.evaluate("() => localStorage.setItem('boleryos.armurerie.v1.' + Instance.current(), '[]')")
    scan.click()
    expect(info).to_contain_text("autre onglet")
    assert saved(page) == []
    assert not errors


def test_scan_ignores_late_results(ui) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    scan = page.locator("#armor-scan")
    expect(scan).to_be_enabled()
    page.evaluate("""parts => {
      Instance.fetchAs = () => new Promise(resolve => {
        window.finishScan = () => resolve(Response.json({parts}));
      });
    }""", OUTFIT)
    scan.click()
    expect(scan).to_be_disabled()
    page.locator("#armor-name").fill("Actuel")
    page.locator("#armor-save").click()
    manual = saved(page)
    page.evaluate("finishScan()")
    expect(page.locator("#armor-scan-message")).to_contain_text("pendant la lecture")
    assert saved(page) == manual
    scan.click()
    page.evaluate("""() => {
      Instance.current = () => 'autre';
      window.dispatchEvent(new CustomEvent('boleryos:instances'));
      finishScan();
    }""")
    expect(scan).to_be_enabled()
    expect(page.locator("#armor-saved-count")).to_have_text("0")
    assert saved(page) is None
    assert not errors

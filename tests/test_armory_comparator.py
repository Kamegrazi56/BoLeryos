"""Comparateur d’armurerie dans les Outils, avec le faux jeu et une réserve fictive."""

import json
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.test_ui_pages import ui  # noqa: F401 — application et navigateur


def test_armory_outfits(ui, game) -> None:
    page, errors, _ = ui
    page.get_by_role("link", name="Outils").click()
    page.get_by_role("tab", name="Calculateur de flotte").focus()
    page.keyboard.press("ArrowDown")
    expect(page).to_have_url(page.base + "/outils#armurerie")
    panel = page.get_by_role("tabpanel", name="Comparateur d’armurerie")
    expect(panel).to_be_visible()
    active = panel.locator(".armor-threshold b")
    expect(active).to_have_text(["+24 %", "−12 %", "−12 %"])
    expect(panel.locator(".armor-effect b")).to_have_count(6)
    page.locator("#armor-pin").click()
    expect(page.locator("#armor-result")).to_contain_text("mêmes bonus")
    page.locator("#armor-same").check()
    expect(page.locator("#armor-delta tbody tr")).to_have_count(9)
    page.locator("#armor-same").uncheck()
    page.get_by_label("Rareté pour Sceau").select_option("5")
    expect(active).to_have_text(["+30 %", "−15 %", "−12 %"])
    bonus = page.locator("#armor-delta tr").filter(has_text="Temps de construction")
    expect(bonus.locator("td")).to_have_text(["−12 %", "−15 %Renforcé"])
    page.locator("#armor-trial").select_option("pairs")
    expect(active).to_have_text(["+18 %", "−12 %", "−12 %"])
    page.locator("#armor-clear").click()
    expect(active).to_have_count(0)
    expect(panel.locator(".armor-effect b")).to_have_count(0)
    page.get_by_label("Collection pour Visière").select_option("3")
    expect(page.locator(".armor-effect b")).to_have_text(["+2 places"])
    expect(active).to_have_count(0)
    page.get_by_label("Collection pour Sceau").select_option("3")
    expect(active).to_have_text(["−12 %"])
    page.locator("#armor-uniform").select_option("5")
    expect(active).to_have_text(["−20 %"])
    expect(page.get_by_label("Rareté pour Console")).to_be_disabled()
    page.locator("#tab-flotte").click()
    page.locator("#tab-armurerie").click()
    expect(active).to_have_text(["−20 %"])
    page.locator("#armor-reset").click()
    expect(page.locator("#armor-trial")).to_have_value("mixed")
    assert not [a for a in game.actions() if a["kind"] != "view"]
    assert not errors


def test_armory_catalog_and_layout(ui) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    catalog = page.locator("#armor-ranks")
    page.get_by_role("button", name="Catalogue des bonus").click()
    expect(page.locator("#armor-catalog")).to_be_focused()
    # Les 30 pièces et 10 paliers doivent rester cohérents avec la fiche vérifiée sur Kael.
    doc = (Path(__file__).parents[1] / "docs" / "armurerie-kael.md").read_text()
    expected = [line.split("|")[3:-1] for line in doc.splitlines()
                if line.startswith("| ") and not line.startswith(("| ---", "| Pièce"))]
    assert len(expected) == 40
    for i in range(5):
        page.locator("#armor-series").select_option(str(i))
        cells = catalog.locator("tbody td").all_text_contents()
        assert [n.split(" place")[0] for n in cells] == [
            v.strip() for row in expected[i * 8:i * 8 + 8] for v in row
        ]
    for width in (1280, 1024, 768, 390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.locator("#panel-armurerie").evaluate("el => el.scrollWidth <= el.clientWidth")
    page.get_by_role("button", name="Retour à l’essai").click()
    expect(page.locator("#armor-title")).to_be_focused()
    assert not errors


def _snapshot(page: Page) -> dict:
    header = page.evaluate("""async () => {
      const {collections, ranks, slots} = await import('/static/armory.js');
      return {slots, ranks, sets: collections.map(({name}) => ({name}))};
    }""")
    stock = [[[] for _ in range(6)] for _ in range(5)]
    stock[3][0] = [1, 4]
    stock[3][1] = [2]
    return {**header, "stock": stock, "plans": [
        {"name": "Actuelle", "parts": [[3, 1], [3, 2]] + [[-1, 0]] * 4},
        {"name": "Test", "hint": "<b>Essai</b>", "parts": [[3, 2], [3, 3], [3, 1], [3, 4]] + [[-1, 0]] * 2},
    ]}


def test_armory_local_import(ui, game) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    data = _snapshot(page)

    def upload() -> None:
        html = "<script>window.executed = true;\nconst donnees = " + json.dumps(data) + ";\n</script>"
        page.locator("#armor-file").set_input_files({
            "name": "exemple.html", "mimeType": "text/html", "buffer": html.encode(),
        })

    upload()
    expect(page.locator("#armor-reference")).to_have_value("plan0")
    expect(page.locator("#armor-trial")).to_have_value("plan1")
    expect(page.locator("#armor-advice")).to_have_text("<b>Essai</b>")
    expect(page.locator("#armor-stock")).to_have_text("4 pièces à obtenir.")
    expect(page.locator(".armor-threshold b")).to_have_text(["−14 %", "−7,5 %"])
    page.locator("#armor-adapt").click()
    expect(page.locator("#armor-advice")).to_be_empty()
    expect(page.locator(".armor-slot .armor-missing")).to_have_count(0)
    expect(page.locator(".armor-effect b")).to_have_text(["+3 places", "+1 place"])
    expect(page.locator(".armor-threshold b")).to_have_text(["−12 %"])
    data["plans"][0]["parts"][0] = [5, 6]
    upload()
    expect(page.locator("#armor-message")).to_contain_text("Import impossible")
    expect(page.locator(".armor-threshold b")).to_have_text(["−12 %"])
    assert not page.evaluate("window.executed")
    page.reload()
    expect(page.locator("#armor-adapt")).to_be_hidden()
    expect(page.locator("#armor-trial option[value='plan0']")).to_have_count(0)
    assert not [a for a in game.actions() if a["kind"] != "view"]
    assert not errors

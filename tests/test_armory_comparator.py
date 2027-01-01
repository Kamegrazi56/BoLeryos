"""Comparateur d’armurerie dans les Outils, avec le faux jeu et une réserve fictive."""

import json
from pathlib import Path

from playwright.sync_api import Page, expect

from tests.test_ui_pages import ui  # noqa: F401 — application et navigateur


def _compose(page: Page, parts: list[tuple[int, int]]) -> None:
    slots = ["Visière", "Plastron", "Gantelet", "Balise", "Console", "Sceau"]
    for slot, (collection, rank) in zip(slots, parts, strict=True):
        page.get_by_label(f"Collection pour {slot}").select_option(str(collection))
        page.get_by_label(f"Rareté pour {slot}").select_option(str(rank))


def test_armory_outfits(ui, game) -> None:
    page, errors, _ = ui
    page.get_by_role("link", name="Outils").click()
    page.get_by_role("tab", name="Calculateur de flotte").focus()
    page.keyboard.press("ArrowDown")
    expect(page).to_have_url(page.base + "/outils#armurerie")
    panel = page.get_by_role("tabpanel", name="Comparateur d’armurerie")
    expect(panel).to_be_visible()
    _compose(page, [(2, 5), (3, 3), (2, 2), (2, 3), (3, 3), (2, 2)])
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
    _compose(page, [(3, 3), (3, 3), (2, 3), (4, 3), (4, 3), (2, 3)])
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
    expect(page.locator("#armor-trial")).to_have_value("set2-5")
    expect(page.locator("#armor-reference")).to_have_value("set2-3")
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


def _save_trial(page: Page, name: str) -> None:
    page.get_by_label("Nom de la tenue").fill(name)
    page.get_by_role("button", name="Enregistrer l’essai").click()
    expect(page.locator("#armor-save-message")).to_contain_text("enregistrée")


def test_armory_menus_without_preset_mixes(ui) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    trial = page.locator("#armor-trial")
    reference = page.locator("#armor-reference")
    expect(trial).to_have_value("set2-5")
    for menu in (trial, reference):
        expect(menu.locator("optgroup")).to_have_count(2)
        expect(menu.locator("optgroup[label='Combinaisons']")).to_have_count(0)
        expect(menu.locator("option[value^='set']")).to_have_count(10)
        expect(menu.locator("option[value='mixed'], option[value='pairs']")).to_have_count(0)
        menu.select_option(label="Aucune pièce")
    expect(page.locator("#armor-count")).to_have_text("0 / 6 pièces")
    expect(page.locator("#armor-result")).to_contain_text("mêmes bonus")

    # Un nom choisi par le joueur peut coïncider avec celui d’un ancien modèle.
    page.get_by_label("Collection pour Visière").select_option("2")
    _save_trial(page, "4 Fournaise + 2 Prisme")
    page.reload()
    for menu in (trial, reference):
        expect(menu.locator("optgroup[label='Combinaisons']")).to_have_count(0)
        expect(menu.get_by_role("option", name="4 Fournaise + 2 Prisme")).to_have_count(1)
        menu.select_option(label="4 Fournaise + 2 Prisme")
    expect(page.locator("#armor-count")).to_have_text("1 / 6 pièces")
    expect(page.locator("#armor-result")).to_contain_text("mêmes bonus")
    assert not errors


def test_saved_outfits_side_by_side(ui, game) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    trial = page.locator("#armor-trial")
    trial.select_option("set1-3")
    _save_trial(page, "Piliers")
    page.get_by_label("Rareté pour Balise").select_option("5")
    _save_trial(page, "Pillage")
    trial.select_option("set4-5")
    _save_trial(page, "Exploration")
    page.locator("#armor-reset").click()
    page.reload()
    page.get_by_role("button", name="Comparer mes tenues").click()
    expect(page.locator("#armor-saved-title")).to_be_focused()
    table = page.locator("#armor-comparison")
    expect(table.locator("thead th")).to_have_text(["Bonus", "Piliers", "Pillage", "Exploration"])
    expect(table.locator("tbody tr")).to_have_count(16)
    cost = table.locator("tr").filter(has_text="Consommation totale de RT")
    expect(cost.locator("td")).to_have_text(["−15 %", "−17,5 %Meilleur", "—"])
    loot = table.locator("tr").filter(has_text="Taux de pillage terrestre")
    expect(loot.locator("td")).to_have_text(["+3 %", "+5 %Meilleur", "—"])
    expect(table.locator("tr").filter(has_text="Quota quotidien").locator("td")).to_have_text(["—", "—", "+10/jMeilleur"])
    page.get_by_role("checkbox", name="Comparer Exploration").uncheck()
    expect(table.locator("tbody tr")).to_have_count(8)
    page.get_by_label("Masquer les bonus identiques").check()
    expect(table.locator("tbody tr")).to_have_count(3)
    page.get_by_role("checkbox", name="Comparer Piliers").uncheck()
    expect(table).to_be_hidden()
    expect(page.locator("#armor-comparison-info")).to_contain_text("au moins deux")
    page.get_by_role("button", name="Tout cocher").click()
    expect(table.locator("thead th")).to_have_count(4)
    page.get_by_role("button", name="Tout décocher").click()
    expect(table).to_be_hidden()
    page.get_by_role("button", name="Charger Pillage").click()
    expect(page.get_by_label("Rareté pour Balise")).to_have_value("5")
    page.locator("#armor-reference").select_option(label="Piliers")
    expect(page.locator("#armor-result")).to_contain_text("3 effets modifiés")
    assert not [a for a in game.actions() if a["kind"] != "view"]
    assert not errors


def test_saved_outfit_edits_and_deletion(ui) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    page.locator("#armor-clear").click()
    page.locator("#armor-name").fill("Test")
    page.locator("#armor-save").click()
    expect(page.locator("#armor-save-message")).to_contain_text("au moins une pièce")
    page.get_by_label("Collection pour Visière").select_option("3")
    page.locator("#armor-name").fill("    ")
    page.locator("#armor-save").click()
    expect(page.locator("#armor-save-message")).to_contain_text("un nom")
    _save_trial(page, "  Fouilles  ")
    page.locator("#armor-pin").click()
    page.get_by_label("Rareté pour Visière").select_option("5")
    page.accept_dialogs = False
    page.locator("#armor-name").fill("FOUILLES")
    page.locator("#armor-save").click()
    assert "Remplacer" in page.dialogs[-1]
    page.get_by_role("button", name="Charger Fouilles").click()
    expect(page.get_by_label("Rareté pour Visière")).to_have_value("3")
    page.accept_dialogs = True
    page.get_by_label("Rareté pour Visière").select_option("4")
    _save_trial(page, "Fouilles")
    expect(page.locator("#armor-saved li")).to_have_count(1)
    expect(page.locator("#armor-reference")).to_have_value("pinned")
    expect(page.locator("#armor-delta tbody td")).to_have_text(["+2 places", "+3 placesRenforcé"])
    page.reload()
    page.locator("#armor-trial").select_option(label="Fouilles")
    expect(page.get_by_label("Rareté pour Visière")).to_have_value("4")
    expect(page.locator("#armor-count")).to_have_text("1 / 6 pièces")
    page.locator("#armor-reference").select_option(label="Fouilles")
    delete = page.get_by_role("button", name="Supprimer Fouilles")
    page.accept_dialogs = False
    delete.click()
    expect(delete).to_be_visible()
    page.accept_dialogs = True
    delete.click()
    expect(page.locator("#armor-count")).to_have_text("1 / 6 pièces")
    expect(page.locator("#armor-trial")).to_have_value("custom")
    expect(page.locator("#armor-reference")).to_have_value("none")
    page.reload()
    expect(page.locator("#armor-saved-count")).to_have_text("0")
    expect(page.locator("#armor-trial option").filter(has_text="Fouilles")).to_have_count(0)
    assert not errors


def test_saved_outfits_import_and_mobile(ui, game) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    name = "<b>Essai</b>" + "x" * 48
    _save_trial(page, name)
    html = "const donnees = " + json.dumps(_snapshot(page)) + ";"
    page.locator("#armor-file").set_input_files({
        "name": "exemple.html", "mimeType": "text/html", "buffer": html.encode(),
    })
    expect(page.locator("#armor-trial")).to_have_value("plan1")
    page.locator("#armor-adapt").click()
    _save_trial(page, "Réserve")
    _save_trial(page, "Variante")
    page.reload()
    expect(page.locator("#armor-adapt")).to_be_hidden()
    page.locator("#armor-trial").select_option(label="Réserve")
    expect(page.locator("#armor-count")).to_have_text("2 / 6 pièces")
    expect(page.get_by_label("Rareté pour Visière")).to_have_value("4")
    table = page.locator("#armor-comparison")
    expect(table.locator("thead th").nth(1)).to_have_text(name)
    expect(table.locator("b")).to_have_count(0)
    for width in (1400, 1024, 768, 390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.locator("#panel-armurerie").evaluate("el => el.scrollWidth <= el.clientWidth")
        if width <= 390:
            assert page.locator("#armor-comparison-wrap").evaluate("el => el.scrollWidth <= el.clientWidth")
    page.locator("#armor-saved input").first.uncheck()
    page.locator("#armor-differences").check()
    expect(page.locator("#armor-comparison-info")).to_contain_text("mêmes bonus")
    expect(table).to_be_hidden()
    assert not [a for a in game.actions() if a["kind"] != "view"]
    assert not errors


def test_saved_outfits_storage_errors(ui) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    _save_trial(page, "Originale")
    key = page.evaluate("() => Object.keys(localStorage).find(k => k.startsWith('boleryos.armurerie.'))")
    assert key.endswith("." + page.evaluate("Instance.current()"))
    page.evaluate("""() => {
        Storage.prototype.setItem = () => { throw new DOMException('Plein', 'QuotaExceededError'); };
    }""")
    page.locator("#armor-name").fill("Nouvelle")
    page.locator("#armor-save").click()
    expect(page.locator("#armor-save-message")).to_contain_text("Modification impossible")
    page.get_by_role("button", name="Supprimer Originale").click()
    expect(page.locator("#armor-manage-message")).to_contain_text("Modification impossible")
    expect(page.locator("#armor-saved li")).to_have_count(1)
    page.reload()
    expect(page.locator("#armor-saved li")).to_contain_text("Originale")
    page.evaluate("key => localStorage.setItem(key, '[]')", key)
    page.locator("#armor-name").fill("Autre")
    page.locator("#armor-save").click()
    expect(page.locator("#armor-save-message")).to_contain_text("autre onglet")
    assert page.evaluate("key => localStorage.getItem(key)", key) == "[]"
    invalid = json.dumps([{"name": "Invalide", "parts": [[9, 0]] * 6}])
    page.evaluate("([key,value]) => localStorage.setItem(key,value)", [key, invalid])
    page.reload()
    expect(page.locator("#armor-save")).to_be_disabled()
    page.locator("#armor-trial").select_option("set1-5")
    expect(page.locator("#armor-save-message")).to_contain_text("illisibles")
    expect(page.locator(".armor-threshold b")).to_have_text(["−20 %", "−25 %"])
    assert page.evaluate("key => localStorage.getItem(key)", key) == invalid
    assert not errors


def test_saved_outfits_per_instance(ui) -> None:
    page, errors, _ = ui
    page.goto(page.base + "/outils#armurerie")
    _save_trial(page, "Principale")
    # La seconde instance est simulée dans ce navigateur du faux jeu.
    page.route("**/api/instances", lambda route: route.fulfill(json={
        "default": "seconde", "instances": [{"id": "seconde", "name": "Seconde", "running": False}],
    }))
    page.reload()
    expect(page.locator("#armor-save")).to_be_enabled()
    expect(page.locator("#armor-saved li")).to_have_count(0)
    _save_trial(page, "Autre tenue")
    page.reload()
    expect(page.locator("#armor-saved strong")).to_have_text(["Autre tenue"])
    page.unroute("**/api/instances")
    page.reload()
    expect(page.locator("#armor-saved strong")).to_have_text(["Principale"])
    assert not errors

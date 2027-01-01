"""Contrôles du panneau et des calculs avec les données du faux chantier."""

from playwright.sync_api import expect

from app.shipbuilding import Change
from tests.test_shipbuilding import CONCORDE, EGIDE, REPORT, fake_report
from tests.test_ui_pages import ui  # noqa: F401


def numbers(page, selector):
    return [int("".join(cell.split())) for cell in page.locator(selector).all_text_contents()]


def open_panel(ui, monkeypatch, report=REPORT):
    page, errors, app = ui
    fake_report(app.state.bot, monkeypatch, report)
    page.goto(page.base + "/reglages#ships")
    expect(page.locator("#shp-start")).to_be_visible()
    assert page.locator("#tab-components, #panel-components").count() == 0
    assert page.get_by_role("tab", name="Construction vaisseaux").is_visible()
    page.click("#shp-scan")
    expect(page.locator("#shp-form")).to_be_visible()
    assert not errors
    return page


def test_shipbuilding_cost_crew_and_planets(ui, monkeypatch):
    page = open_panel(ui, monkeypatch)
    page.fill("#shp-qty", "2")
    assert numbers(page, "#shp-resourceRows td") == [410152, 820304, 100311, 200622, 95959, 191918]
    assert numbers(page, "#shp-resourceFoot td") == [606422, 1212844]
    assert numbers(page, "#shp-staffRows tr:first-child td:not(:last-child)") == [14, 10, 4, 3, 6]
    assert page.inner_text("#shp-verdict") == "Il manque 2 pilotes"
    assert page.is_enabled("#shp-add")
    page.click("#shp-dock summary")
    assert numbers(page, "#shp-dockFoot td") == [4, 10, 2, 4]
    page.click("#shp-minus")
    assert page.inner_text("#shp-verdict") == "Équipage suffisant"
    page.click("#shp-plus")
    page.click("#shp-add")
    expect(page.locator(".queueCrew")).to_contain_text("Il manque 2 pilotes")
    assert numbers(page, "#shp-outcome b") == [2, 2, 4]
    page.click("label:has(#shp-parts)")
    assert numbers(page, "#shp-partRows td:nth-child(2)") == [2, 4]
    assert numbers(page, "#shp-resourceFoot td") == [1594, 3188]
    page.select_option("#shp-cycle", "repeat")
    page.click("#shp-add")
    expect(page.locator("#shp-queue .qRow")).to_have_count(2)
    assert numbers(page, "#shp-queue .priceLine b") == [822890, 201138, 192004, 1216032]
    assert "Il manque 2 pilotes" in page.inner_text(".queueCrew")
    page.get_by_role("button", name=EGIDE).click()
    assert page.inner_text("#shp-verdict") == "Équipage suffisant"
    assert numbers(page, "#shp-resourceRows td:nth-child(2)") == [389644, 95295, 91161]
    assert not page.locator("#shp-queue .qRow").count()
    page.check("#shp-all")
    expect(page.locator("#shp-queue .qRow")).to_have_count(2)
    page.locator("#shp-queue .pencil").first.click()
    page.fill("#shp-qty", "1")
    page.click("#shp-add")
    expect(page.locator(".queueCrew")).to_contain_text("Équipage suffisant")
    assert numbers(page, "#shp-outcome b") == [2, 1, 3]
    page.reload()
    expect(page.locator("#shp-queue .qRow")).to_have_count(2)
    page.locator("#shp-queue .trash").first.click()
    expect(page.locator(".queueCrew")).to_contain_text("aucun équipage requis")
    workshop = ui[2].state.bot.workshop
    data = workshop.payload()
    assert data["queue"][0]["repeat"] and data["queue"][0]["mode"] == "parts"
    workshop.change(Change(revision=data["revision"], id=data["queue"][0]["id"]))
    expect(page.locator("#shp-queue .qRow")).to_have_count(0, timeout=8000)
    assert not ui[1]


def test_shipbuilding_mobile_and_unknown_staff(ui, monkeypatch):
    first, *others = REPORT["planets"]
    report = {**REPORT, "planets": [{**first, "staff": {**first["staff"], "pilote": None}}, *others]}
    page = open_panel(ui, monkeypatch, report)
    assert "à vérifier" in page.inner_text("#shp-verdict")
    for value in ("0", "-1", "1.5", "1000000001", ""):
        page.fill("#shp-qty", value)
        assert page.is_disabled("#shp-add") and page.is_visible("#shp-error")
        assert page.inner_text("#shp-resourceFoot td:last-child") == "—"
    page.fill("#shp-qty", "2")
    page.click("label:has(#shp-parts)")
    page.click("#shp-add")
    expect(page.locator("#shp-queue .qRow")).to_have_count(1)
    page.click("#shp-dock summary")
    for width in (1400, 1150, 980, 740, 412, 390, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.locator("#shp-root").evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
    page.select_option("#shp-mobileWorld", EGIDE)
    assert page.is_checked("#shp-direct")
    page.select_option("#shp-mobileWorld", CONCORDE)
    assert page.is_checked("#shp-parts") and page.input_value("#shp-qty") == "2"
    assert not ui[1]


def test_refresh_during_edit_keeps_the_saved_order_if_the_new_model_disappears(ui, monkeypatch):
    report = dict(REPORT)
    page = open_panel(ui, monkeypatch, report)
    page.click("#shp-add")
    page.click("#shp-queue .pencil")
    page.select_option("#shp-model", "autre")
    page.fill("#shp-qty", "4")
    report["models"] = REPORT["models"][:1]
    page.click("#shp-scan")
    expect(page.locator("#shp-scanState")).to_contain_text("1 modèle ·")
    expect(page.locator("#shp-cancel")).to_be_hidden()
    expect(page.locator("#shp-msg")).to_contain_text("Vérifiez la file")
    expect(page.locator("#shp-model")).to_have_value("anode")
    expect(page.locator("#shp-qty")).to_have_value("1")
    expect(page.locator("#shp-queue .qty")).to_have_text("1")
    assert not ui[1]

"""Contrôles du panneau et des calculs avec les données du faux chantier."""

from copy import deepcopy
from unittest.mock import AsyncMock

from playwright.sync_api import Page, expect

from app.shipbuilding import Change
from tests.test_fleet_calculator import MODULE
from tests.test_shipbuilding import CONCORDE, EGIDE, REPORT, fake_report
from tests.test_shipyard import _made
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


def scan_eight_planets(ui, monkeypatch, images=None):
    page, _, app = ui
    bot = app.state.bot
    scan = bot.workshop._read_report
    monkeypatch.setattr(bot.supervisor, "_scope", lambda: "univers-test")
    bot.inventory.set([
        {"name": f"Monde {i}", "coords": f"A01 01 0{i + 1}", "levels": {},
         "units": {"pilote": 0, "technicien": 0, "informaticien": 0}} for i in (7, 6)
    ], "test", scope="univers-test")

    async def read_game():
        # Installer le module du faux jeu dans la boucle du navigateur du bot.
        await bot._page.route("**/assets/useGameStore-yard.js",
                              lambda route: route.fulfill(content_type="text/javascript", body=MODULE))
        await bot._page.evaluate("""async images => {
          const {catalogue} = await import("/assets/useGameStore-yard.js");
          const models = Array.from({length:8}, (_, i) => {
            const weapon = "weapon_" + i, shield = "shield_" + i;
            const crewReq = i === 6 ? {pilote:1} : {pilote:400,technicien:150,informaticien:60,soldat:2};
            catalogue.push({id:weapon,name:"Laser " + i,cost:{fer:100}},
              {id:shield,name:"Bouclier " + i,cost:{cristal:100}});
            return {id:"m" + i, name:"Modèle " + i, active:i<6, imageUrl:images?.[i], components:{infra:"infra_chasseur",
              weapon:{id:weapon,count:2},shield:{id:shield,count:1}},
              stats:{crewReq,cost:{fer:1000,cristal:200,ether:100}}};
          });
          const planets = models.map((_, i) => ({id:"p" + i,name:"Monde " + i,
            spatialLocation:{address:"A01 01 0" + (i+1)},percent:0,shipModels:structuredClone(models),
            groundUnits:{pilote:5000,technicien:5000,informaticien:5000,soldat:10.7},ships:i<6?{m0:i,m7:1}:{}}));
          planets[6].groundUnits = {pilote:0,soldat:10};
          planets[7].groundUnits = {soldat:10};
          planets[7].shipModels[6].stats.crewReq.technicien = 0;
          window.fleetState = {activePlanetId:"p0", planets, reductions:{shipyard:{costReductionPct:7.03}}};
        }""", images)
        return await scan()

    monkeypatch.setattr(bot.workshop, "_read_report", read_game)
    page.goto(page.base + "/reglages#ships")
    with page.expect_response("**/shipbuilding/scan") as result:
        page.click("#shp-scan")
    assert result.value.status == 200 and len(result.value.json()["report"]["components"]) == 17
    expect(page.locator("#shp-model option")).to_have_count(8)
    expect(page.locator("#shp-mobileWorld option")).to_have_count(8)
    return page


def test_scan_button_reads_eight_planets_from_the_game(ui, game, monkeypatch):
    page = scan_eight_planets(ui, monkeypatch)
    page.get_by_role("button", name="Monde 3").click()
    page.fill("#shp-qty", "2")
    assert numbers(page, "#shp-resourceRows td") == [929, 1859, 185, 371, 92, 185]
    assert numbers(page, "#shp-staffRows tr:last-child td:not(:last-child)") == [10, 8, 2, 2, 4]
    assert page.inner_text("#shp-verdict") == "Il manque 2 soldats"
    page.click("label:has(#shp-parts)")
    assert numbers(page, "#shp-partRows td:nth-child(2)") == [2, 4, 2]
    assert not ui[1] and not game.actions()


def test_scan_displays_seven_imgbb_images_and_one_catalogue_image(ui, game, monkeypatch):
    page, errors, _ = ui
    custom = [f"https://i.ibb.co/Exemple{i}/Modele-{i}.png" for i in range(7)]
    catalogue = "/ships/default/ship-1.webp"
    expected = [*custom, "https://aleryos.com" + catalogue]
    requests = []

    def serve(route):
        requests.append((route.request.url, route.request.headers.get("referer")))
        route.fulfill(content_type="image/svg+xml",
                      body='<svg xmlns="http://www.w3.org/2000/svg" width="72" height="48"/>')

    page.route("https://i.ibb.co/**", serve)
    page.route("https://aleryos.com/**", serve)
    scan_eight_planets(ui, monkeypatch, [*custom, catalogue])
    image = page.locator("#shp-visual img")
    for i, url in enumerate(expected):
        page.select_option("#shp-model", f"m{i}")
        expect(image).to_have_attribute("src", url, timeout=2500)
        expect(image).to_be_visible()
        expect(page.locator("#shp-visual svg")).to_be_hidden()
    assert set(requests) == {(url, None) for url in expected}
    page.reload()
    expect(image).to_have_attribute("src", custom[0])
    expect(image).to_be_visible()
    assert not errors and not game.actions()


def test_ship_image_follows_the_model_across_planets(ui, monkeypatch):
    page, errors, _ = ui
    requests = []

    def serve(route):
        requests.append((route.request.url, route.request.headers.get("referer")))
        width = 300 if route.request.url.endswith("anode.webp") else 160
        route.fulfill(content_type="image/svg+xml", body=f'<svg xmlns="http://www.w3.org/2000/svg" '
                      f'width="{width}" height="120"><path fill="cyan" d="M0 5 L150 60 L0 115 L30 60Z"/></svg>')

    page.route("https://aleryos.com/**", serve)
    raw = deepcopy(REPORT)
    a, b = raw["models"]
    a["imageUrl"], b["imageUrl"] = "/ships/test/anode.webp", "/ships/test/autre.webp"
    b["role"] = a["role"]
    open_panel(ui, monkeypatch, raw)
    image = page.locator("#shp-visual img")
    expect(image).to_be_visible(timeout=2500)
    expect(page.locator("#shp-visual svg")).to_be_hidden()
    assert image.evaluate("el => el.naturalWidth") == 300
    page.click("label:has(#shp-parts)")
    page.fill("#shp-qty", "2")
    assert requests == [("https://aleryos.com/ships/test/anode.webp", None)]
    page.select_option("#shp-model", "autre")
    expect(image).to_have_attribute("src", "https://aleryos.com/ships/test/autre.webp")
    expect(image).to_be_visible()
    assert image.evaluate("el => el.naturalWidth") == 160
    page.set_viewport_size({"width": 320, "height": 900})
    page.select_option("#shp-mobileWorld", EGIDE)
    expect(image).to_have_attribute("src", "https://aleryos.com/ships/test/autre.webp")
    expect(image).to_be_visible()
    assert page.locator("#shp-root").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    page.select_option("#shp-model", "anode")
    page.click("label:has(#shp-direct)")
    page.select_option("#shp-mobileWorld", CONCORDE)
    assert page.input_value("#shp-model") == "anode" and page.is_checked("#shp-direct")
    expect(image).to_have_attribute("src", "https://aleryos.com/ships/test/anode.webp")
    expect(image).to_be_visible()
    assert not errors


def test_ship_image_falls_back_and_recovers_on_a_new_scan(ui, monkeypatch):
    page, errors, _ = ui
    raw = deepcopy(REPORT)
    url = "https://i.ibb.co/Exemple1/absente.png"
    raw["models"][0]["imageUrl"] = url
    page.route(url, lambda route: route.fulfill(status=404))
    with page.expect_response(url, timeout=4000):
        open_panel(ui, monkeypatch, raw)
    image, shape = page.locator("#shp-visual img"), page.locator("#shp-visual svg")
    expect(image).to_be_hidden()
    expect(shape).to_be_visible()
    assert page.is_enabled("#shp-add")
    page.unroute(url)
    page.route(url, lambda route: route.fulfill(content_type="image/svg+xml",
               body='<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48"/>'))
    page.click("#shp-scan")
    expect(image).to_be_visible()
    expect(shape).to_be_hidden()
    page.set_viewport_size({"width": 390, "height": 900})
    height = page.locator("#shp-visual").bounding_box()["height"]
    page.select_option("#shp-model", "autre")
    expect(shape).to_be_visible()
    expect(image).to_have_count(0)
    assert page.locator("#shp-visual").bounding_box()["height"] == height
    assert not errors


def test_ship_image_from_a_previous_selection_cannot_replace_the_new_one(ui, monkeypatch):
    page, errors, _ = ui
    raw = deepcopy(REPORT)
    for model in raw["models"]:
        model["imageUrl"] = "/ships/test/" + model["id"] + ".png"
    pending = []
    page.route("https://aleryos.com/ships/test/anode.png", lambda route: pending.append(route))
    page.route("https://aleryos.com/ships/test/autre.png", lambda route: route.fulfill(
        content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="72" height="48"/>'))
    open_panel(ui, monkeypatch, raw)
    expect(page.locator("#shp-visual svg")).to_be_visible()
    page.select_option("#shp-model", "autre")
    displayed = page.locator("#shp-visual img")
    expect(displayed).to_be_visible()
    pending[0].fulfill(content_type="image/svg+xml",
                       body='<svg xmlns="http://www.w3.org/2000/svg" width="160" height="48"/>')
    expect(displayed).to_have_attribute("src", "https://aleryos.com/ships/test/autre.png")
    assert displayed.evaluate("el => el.naturalWidth") == 72
    expect(page.locator("#shp-visual svg")).to_be_hidden()
    assert not errors


def test_planet_switch_keeps_the_selection_and_targets_the_chosen_queue(ui, game, monkeypatch) -> None:
    page = open_panel(ui, monkeypatch)
    workshop = ui[2].state.bot.workshop
    before = workshop.payload()
    page.select_option("#shp-model", "autre")
    page.click("label:has(#shp-parts)")
    page.fill("#shp-qty", "5")
    page.get_by_role("button", name=EGIDE).click()
    expect(page.locator("#shp-queueTitle")).to_have_text("File de " + EGIDE)
    assert page.input_value("#shp-model") == "autre" and page.is_checked("#shp-parts")
    assert page.input_value("#shp-qty") == "5"
    assert numbers(page, "#shp-staffRows tr:first-child td:not(:last-child)") == [14, 0, 14, 2, 10]
    assert numbers(page, "#shp-resourceFoot td") == [530, 2659]

    page.fill("#shp-qty", "8")
    page.get_by_role("button", name=CONCORDE).click()
    assert page.input_value("#shp-model") == "autre" and page.is_checked("#shp-parts")
    assert page.input_value("#shp-qty") == "8"
    assert numbers(page, "#shp-staffRows tr:first-child td:not(:last-child)") == [14, 10, 4, 2, 16]
    assert numbers(page, "#shp-resourceFoot td") == [560, 4480]
    assert workshop.payload() == before

    page.get_by_role("button", name=EGIDE).click()
    page.click("#shp-add")
    expect(page.locator("#shp-queue .qRow")).to_have_count(1)
    order, = workshop.payload()["queue"]
    assert (order["planet"], order["model"], order["mode"], order["qty"]) == (EGIDE, "autre", "parts", 8)
    assert "repeat" not in order
    page.get_by_role("button", name=CONCORDE).click()
    expect(page.locator("#shp-queue .qRow")).to_have_count(0)
    assert workshop.payload()["queue"] == [order]
    assert not ui[1] and not game.actions()


def test_switch_while_editing_carries_the_fields_without_moving_the_order(ui, game, monkeypatch) -> None:
    page = open_panel(ui, monkeypatch)
    workshop = ui[2].state.bot.workshop
    page.click("#shp-add")
    expect(page.locator("#shp-queue .qRow")).to_have_count(1)
    original, = workshop.payload()["queue"]
    page.fill("#shp-qty", "7")
    page.click("#shp-queue .pencil")
    page.fill("#shp-qty", "3")
    page.click("#shp-cancel")
    expect(page.locator("#shp-qty")).to_have_value("7")

    page.click("#shp-queue .pencil")
    page.select_option("#shp-model", "autre")
    page.fill("#shp-qty", "5")
    page.click("label:has(#shp-parts)")
    page.set_viewport_size({"width": 390, "height": 900})
    page.select_option("#shp-mobileWorld", EGIDE)
    expect(page.locator("#shp-cancel")).to_be_hidden()
    expect(page.locator("#shp-add")).to_have_text("Ajouter à la file")
    assert page.input_value("#shp-model") == "autre" and page.is_checked("#shp-parts")
    assert page.input_value("#shp-qty") == "5"
    assert workshop.payload()["queue"] == [original]
    page.click("#shp-add")
    expect(page.locator("#shp-queue .qRow")).to_have_count(1)
    first, second = workshop.payload()["queue"]
    assert first == original and second["planet"] == EGIDE and second["id"] != original["id"]
    assert not ui[1] and not game.actions()


def check_first_ship_preview(page: Page) -> None:
    page.fill("#shp-qty", "2")
    assert numbers(page, "#shp-resourceRows td") == [410152, 820304, 100311, 200622, 95959, 191918]
    assert numbers(page, "#shp-resourceFoot td") == [606422, 1212844]
    assert numbers(page, "#shp-staffRows tr:first-child td:not(:last-child)") == [14, 10, 4, 3, 6]
    assert numbers(page, "#shp-staffRows tr:last-child td:not(:last-child)") == [10, 4, 6, 2, 4]
    assert page.inner_text("#shp-verdict") == "Il manque 2 pilotes"
    assert page.is_enabled("#shp-add")
    page.click("#shp-dock summary")
    assert numbers(page, "#shp-dockFoot td") == [4, 10, 2, 4]
    page.click("#shp-minus")
    assert page.inner_text("#shp-verdict") == "Équipage suffisant"
    page.click("#shp-plus")


def test_shipbuilding_cost_crew_and_planets(ui, monkeypatch):
    first, *others = REPORT["planets"]
    planet = {**first, "staff": {**first["staff"], "soldat": 10.875}}
    page = open_panel(ui, monkeypatch, {**REPORT, "planets": [planet, *others]})
    check_first_ship_preview(page)
    page.click("#shp-add")
    expect(page.locator(".queueCrew")).to_contain_text("Il manque 2 pilotes")
    assert numbers(page, "#shp-outcome b") == [2, 2, 4]
    page.click("label:has(#shp-parts)")
    assert numbers(page, "#shp-partRows td:nth-child(2)") == [2, 4]
    assert numbers(page, "#shp-resourceFoot td") == [1594, 3188]
    page.click("#shp-add")
    expect(page.locator("#shp-queue .qRow")).to_have_count(2)
    assert numbers(page, "#shp-queue .priceLine b") == [822890, 201138, 192004, 1216032]
    assert "Il manque 2 pilotes" in page.inner_text(".queueCrew")
    page.get_by_role("button", name=EGIDE).click()
    assert page.inner_text("#shp-verdict") == "Équipage suffisant"
    assert page.is_checked("#shp-parts")
    assert numbers(page, "#shp-resourceFoot td") == [1511, 3025]
    page.click("label:has(#shp-direct)")
    assert numbers(page, "#shp-resourceRows td:nth-child(2)") == [389644, 95295, 91161]
    assert not page.locator("#shp-queue .qRow").count()
    page.check("#shp-all")
    expect(page.locator("#shp-queue .qRow")).to_have_count(2)
    page.locator("#shp-queue .pencil").first.click()
    page.fill("#shp-qty", "1")
    page.click("#shp-add")
    expect(page.locator(".queueCrew")).to_contain_text("Équipage suffisant")
    assert numbers(page, "#shp-outcome b") == [2, 1, 3]
    page.get_by_role("button", name=EGIDE).click()
    assert page.input_value("#shp-qty") == "1"
    assert numbers(page, "#shp-outcome b") == [0, 0, 1]
    page.reload()
    expect(page.locator("#shp-queue .qRow")).to_have_count(2)
    page.locator("#shp-queue .trash").first.click()
    expect(page.locator(".queueCrew")).to_contain_text("aucun équipage requis")
    workshop = ui[2].state.bot.workshop
    data = workshop.payload()
    assert data["queue"][0]["mode"] == "parts"
    workshop.change(Change(revision=data["revision"], id=data["queue"][0]["id"]))
    expect(page.locator("#shp-queue .qRow")).to_have_count(0, timeout=8000)
    assert not ui[1]


def test_shipbuilding_mobile_and_unknown_staff(ui, monkeypatch):
    monkeypatch.setattr(ui[2].state.bot.inventory_reader, "update", AsyncMock(return_value=None))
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
    assert page.is_checked("#shp-parts") and page.input_value("#shp-qty") == "2"
    page.fill("#shp-qty", "8")
    page.select_option("#shp-mobileWorld", CONCORDE)
    assert page.is_checked("#shp-parts") and page.input_value("#shp-qty") == "8"
    expect(page.locator("#shp-queue .qty")).to_have_text("2")
    for value, planet in [("0", EGIDE), ("", CONCORDE)]:
        page.fill("#shp-qty", value)
        page.select_option("#shp-mobileWorld", planet)
        assert page.input_value("#shp-qty") == value and page.is_disabled("#shp-add")
    assert not ui[1]


def test_missing_crew_on_two_colonies_in_preview_and_queue(ui, game, monkeypatch):
    page = scan_eight_planets(ui, monkeypatch)
    # Cinq cases absentes faussaient 7 bilans sur l'avant-dernière planète et 8 sur la dernière.
    for planet in range(8):
        page.get_by_role("button", name=f"Monde {planet}").click()
        for model in range(8):
            page.select_option("#shp-model", f"m{model}")
            expected = "Équipage suffisant"
            if planet >= 6:
                expected = ("Il manque 1 pilote" if model == 6 else
                            "Il manque 400 pilotes, 150 techniciens et 60 informaticiens")
            elif planet >= 4 and model != 6:
                expected = "Il manque 2 soldats"
            assert page.inner_text("#shp-verdict") == expected, (planet, model)
    page.select_option("#shp-model", "m6")
    assert page.inner_text("#shp-verdict") == "Il manque 1 pilote"
    assert numbers(page, "#shp-staffRows td:not(:last-child)") == [0, 0, 0, 1, 1]
    page.click("#shp-add")
    expect(page.locator(".queueCrew")).to_contain_text("Il manque 1 pilote")
    page.reload()
    page.get_by_role("button", name="Monde 7").click()
    expect(page.locator(".queueCrew")).to_contain_text("Il manque 1 pilote")
    assert not ui[1] and not game.actions()


def test_proven_shortage_remains_visible_with_an_unknown_job(ui, monkeypatch):
    raw = deepcopy(REPORT)
    raw["planets"][0]["staff"]["technicien"] = None
    monkeypatch.setattr(ui[2].state.bot.inventory_reader, "update", AsyncMock(return_value=None))
    page = open_panel(ui, monkeypatch, raw)
    assert page.inner_text("#shp-verdict") == "Équipage à vérifier"
    page.fill("#shp-qty", "2")
    assert "Il manque 2 pilotes" in page.inner_text("#shp-verdict")
    assert "à vérifier" in page.inner_text("#shp-verdict")
    assert "—" in page.inner_text("#shp-staffRows")
    page.click("#shp-add")
    expect(page.locator(".queueCrew")).to_contain_text("Il manque 2 pilotes")
    assert "à vérifier" in page.inner_text(".queueCrew")
    page.set_viewport_size({"width": 320, "height": 900})
    assert page.locator("#shp-root").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert not ui[1]


def test_unknown_docked_model_only_allows_a_minimum_shortage(ui, monkeypatch):
    raw = deepcopy(REPORT)
    raw["planets"][0]["dock"]["ancien"] = 1
    page = open_panel(ui, monkeypatch, raw)
    assert page.inner_text("#shp-verdict") == "Équipage à vérifier"
    page.fill("#shp-qty", "2")
    assert "Il manque au moins 2 pilotes" in page.inner_text("#shp-verdict")
    assert page.is_hidden("#shp-crewList")
    page.click("label:has(#shp-parts)")
    page.click("#shp-add")
    expect(page.locator(".queueCrew")).to_contain_text("aucun équipage requis")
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


def test_click_runs_only_the_visible_queue_once_and_keeps_edits_out_of_the_game(ui, game, monkeypatch) -> None:
    page = open_panel(ui, monkeypatch)
    assert not page.locator("#shp-cycle, [data-feature=ships], [data-feature-head=ships], [data-dot=ships]").count()
    button = page.locator("#shp-run")
    expect(button).to_be_disabled()
    page.select_option("#shp-model", "autre")
    page.click("label:has(#shp-parts)")
    for planet, qty in [(CONCORDE, "2"), (EGIDE, "3")]:
        page.get_by_role("button", name=planet).click()
        page.fill("#shp-qty", qty)
        page.click("#shp-add")
        expect(button).to_be_enabled()
    assert not game.actions() and not page.locator(".assemblyRow").count()
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.url.endswith("/shipbuilding/run") else None)
    with page.expect_response("**/shipbuilding/run", timeout=60000) as response:
        button.evaluate("b => { b.click(); b.click(); }")
        expect(button).to_be_disabled()
        expect(button).to_contain_text("en cours")
    assert response.value.ok and len(posts) == 1
    expect(page.locator("#shp-assemblies .qty")).to_have_text("3")
    expect(page.locator("#shp-runMsg")).to_contain_text("1 lancement confirmé")
    assert _made(game, "component") == [(EGIDE, "Chasseur", 3)]
    page.get_by_role("button", name=CONCORDE).click()
    expect(page.locator("#shp-queue .qty")).to_have_text("2")
    expect(page.locator(".assemblyRow")).to_have_count(0)
    page.check("#shp-all")
    expect(button).to_have_text("Lancer toutes les files")
    with page.expect_response("**/shipbuilding/run", timeout=60000):
        button.click()
    expect(page.locator("#shp-assemblyCount")).to_have_text("5 vaisseaux")
    expect(button).to_be_disabled()
    assert len(posts) == 2 and _made(game, "component") == [(EGIDE, "Chasseur", 3), (CONCORDE, "Chasseur", 2)]
    assert not _made(game, "ship") and not ui[1]


def test_assembly_editor_survives_reload_and_only_changes_one_planet(ui, game, monkeypatch) -> None:
    page = open_panel(ui, monkeypatch)
    workshop = ui[2].state.bot.workshop
    scope = workshop.scope()
    data = workshop.store.read(scope)
    for planet in (CONCORDE, EGIDE):
        line = {"model": "autre", "planet": planet, "mode": "parts", "qty": 7}
        data.change(Change(revision=data.revision, line=line))
        data.confirm(data.queue[0], "infra_chasseur", 7)
    workshop.store.save(scope, data)
    page.reload()
    rows = page.locator("#shp-assemblies")
    expect(rows.locator(".qty")).to_have_text("7")
    rows.locator(".pencil").click()
    for width in (1400, 980, 740, 412, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.locator("#shp-root").evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
    rows.locator("input").fill("0")
    rows.locator(".check").click()
    assert rows.locator("input").evaluate("el => !el.validity.valid")
    rows.locator("input").press("Escape")
    expect(rows.locator(".qty")).to_have_text("7")
    rows.locator(".pencil").click()
    rows.locator("input").fill("4")
    rows.locator(".check").click()
    expect(rows.locator(".qty")).to_have_text("4")
    page.reload()
    expect(rows.locator(".qty")).to_have_text("4")
    page.accept_dialogs = False
    rows.locator(".trash").click()
    expect(rows.locator(".qty")).to_have_text("4")
    page.accept_dialogs = True
    rows.locator(".trash").click()
    expect(rows.locator(".qty")).to_have_count(0)
    page.select_option("#shp-mobileWorld", EGIDE)
    expect(rows.locator(".qty")).to_have_text("7")
    assert not game.actions() and not ui[1]

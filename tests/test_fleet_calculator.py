"""Lecture des modules du faux chantier et sauvegarde locale du calculateur."""

from app.fleet_calculator import SCAN, FleetReport, FleetReportStore
from tests.test_ui_pages import ui  # noqa: F401 — application et navigateur

MODULE = """
export const store = {getState: () => ({playerState: window.fleetState})};
export const catalogue = [
  {id:"infra_chasseur", name:"Chasseur", cost:{fer:500, cristal:100, ether:50}},
  {id:"hangar", name:"Hangar léger", cost:{fer:101}},
];
export function duration(cost, planet) {
  const {chantierSpatial, matriceCoalescence, ignoreArmoryProductionTime} = planet.buildings;
  return 20000 / chantierSpatial;
}
export function reduction(state) {
  return state.reductions.shipyard.costReductionPct ?? state.maxBuildingCostReductionPct;
}
export function discount(cost, planet) {
  const factor = 1-planet.percent/100;
  return {fer:Math.floor(cost.fer * factor), ether:Math.floor(0)};
}
"""

REPORT = {
    "planet": "Test", "globalPct": 10, "localPct": 5,
    "models": [{"id": "m", "name": "Cargo", "cost": [101, 80, 20], "timeMs": 6670,
                "parts": {"infra_chasseur": 1, "hangar": 3}}],
    "components": [{"id": "infra_chasseur", "name": "Chasseur", "cost": [500, 100, 50]},
                   {"id": "hangar", "name": "Hangar léger", "cost": [101, 0, 0]}],
}


def test_read_fleet(game_client, game):
    page = game_client.app.state.bot._page

    async def setup():
        await page.route("**/assets/useGameStore-test.js",
                         lambda route: route.fulfill(content_type="text/javascript", body=MODULE))
        await page.evaluate("""async () => {
          const model = {id:"m", name:"Cargo", stats:{cost:{fer:101,cristal:80,ether:20}},
            components:{infra:"infra_chasseur", weapon:{id:null,count:0},
              hangars:[{id:"hangar", count:1}, {id:"hangar", count:2}]}};
          window.fleetState = {activePlanetId:2, reductions:{shipyard:{costReductionPct:10}},
            planets:[{id:1,shipModels:[model]},
                     {id:2,name:"Test",buildings:{chantierSpatial:3},percent:5,shipModels:[model]}]};
          await import("/assets/useGameStore-test.js");
        }""")

    game_client.portal.call(setup)
    assert game_client.post("/api/tools/fleet/scan").json() == REPORT
    game_client.portal.call(page.evaluate, "window.fleetState.planets[0].shipModels[0].components.infra='inconnu'")
    assert game_client.post("/api/tools/fleet/scan").status_code == 502
    assert game_client.get("/api/tools/fleet").json() == REPORT
    assert not [a for a in game.actions() if a["kind"] != "view"]


def test_reopen_fleet_per_instance(tmp_path):
    report = FleetReport.model_validate(REPORT)
    FleetReportStore(str(tmp_path)).save(report)
    assert FleetReportStore(str(tmp_path)).read() == report
    assert FleetReportStore(str(tmp_path / "autre")).read() is None


def test_fleet_calculator(ui, monkeypatch):
    from playwright.sync_api import expect

    page, errors, app = ui
    bot = app.state.bot
    evaluate = bot._page.evaluate
    second = {"id": "b", "name": "Sonde", "cost": [40, 0, 0], "timeMs": 60000, "parts": {"infra_chasseur": 1}}
    report = {**REPORT, "models": [*REPORT["models"], second]}

    async def read(script, *args, **kwargs):
        if script == SCAN:
            return report
        return await evaluate(script, *args, **kwargs)

    monkeypatch.setattr(bot._page, "evaluate", read)
    page.get_by_role("link", name="Outils").click()
    page.get_by_role("tab", name="Calculateur de flotte").click()
    scan = page.get_by_role("button", name="Scanner le chantier")
    scan.click()
    cargo = page.get_by_label("À construire pour Cargo")
    cargo.fill("2")
    page.get_by_label("À construire pour Sonde").fill("1")
    totals = page.locator("#fleet-summary")
    expect(totals.locator("dd")).to_have_text(["205", "136", "34", "1 min 13,34 s"])
    detail = page.locator("#fleet-parts")
    expect(detail.get_by_role("row", name="Chasseur 3 1 282 256 128")).to_be_visible()
    expect(detail.get_by_role("row", name="Hangar léger 6 517 0 0")).to_be_visible()
    cargo.fill("1.2")
    expect(totals).to_contain_text("nombre entier")
    expect(detail).to_be_empty()
    cargo.fill("2")
    scan.click()
    expect(page.locator("#fleet-status")).to_have_text("Chantier actualisé.")
    expect(cargo).to_have_value("2")
    page.set_viewport_size({"width": 390, "height": 844})
    assert detail.locator(".cons-wrap").evaluate("el => el.scrollWidth <= el.clientWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.reload()
    expect(page.locator("#fleet-status")).to_have_text("Dernier relevé chargé.")
    expect(cargo).to_have_value("0")
    assert not errors

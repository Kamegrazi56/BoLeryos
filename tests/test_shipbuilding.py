"""Le nouveau chantier sur le faux jeu, du relevé à la confirmation des lots."""

import pytest
from playwright.async_api import Error as BrowserError
from pydantic import ValidationError

from app import builder, quantity_pass
from app.features import FEATURES
from app.fleet_calculator import SCAN
from app.shipbuilding import Change, WorkshopStore, YardReport
from tests.test_fleet_calculator import MODULE
from tests.test_shipyard import CONCORDE, EGIDE, STRATE, _made

API = "/api/shipbuilding"
MODEL = {"id": "anode", "name": "Anode", "role": "military", "hull": "infra_chasseur",
         "crew": {"pilote": 3, "technicien": 1, "soldat": 2}, "cost": [410152, 100311, 95959],
         "parts": {"infra_chasseur": 1, "weapon_laser": 2}}
OTHER = {"id": "autre", "name": "Transpo civil cuir", "role": "civil", "hull": "infra_chasseur",
         "crew": {"pilote": 2}, "cost": [406248, 99357, 95046], "parts": {"infra_chasseur": 1}}
REPORT = {"models": [MODEL, OTHER], "components": [
    {"id": "infra_chasseur", "name": "Chasseur", "cost": [431, 86, 43]},
    {"id": "weapon_laser", "name": "Canon laser", "cost": [431, 86, 0]},
], "active": CONCORDE, "globalPct": 0, "planets": [
    {"name": name, "coords": addr, "localPct": pct, "staff": {"pilote": 14, "technicien": 11, "soldat": 10},
     "dock": {"anode": 2, "autre": 2} if name == CONCORDE else {}}
    for name, addr, pct in [(CONCORDE, "Z25 95 16", 0), (EGIDE, "M69 38 06", 5), (STRATE, "R59 75 43", 0)]
]}
LINE = {"model": "anode", "planet": CONCORDE, "qty": 2, "mode": "ship", "repeat": False}


def fake_report(bot, monkeypatch, report=REPORT):
    original = bot._page.evaluate

    async def evaluate(script, *args, **kwargs):
        if script == SCAN and args == ("workshop",):
            if isinstance(report, Exception):
                raise report
            return report
        return await original(script, *args, **kwargs)

    monkeypatch.setattr(bot._page, "evaluate", evaluate)


@pytest.fixture
def yard_page(game_client):
    bot = game_client.app.state.bot
    page = bot._page

    async def prepare():
        module = MODULE.replace('id:"hangar"', 'id:"weapon_laser"').replace("Hangar léger", "Canon laser")
        await page.route("**/assets/useGameStore-yard.js",
                         lambda route: route.fulfill(content_type="text/javascript", body=module))
        await page.evaluate("""async report => {
          const model = {id:"anode", name:"Anode", role:"military", stats:{crewReq:{pilote:3,soldat:2},
            cost:{fer:410152,cristal:100311,ether:95959}}, components:{infra:"infra_chasseur",
            weapon:{id:"weapon_laser",count:2},shield:{count:0}}};
          window.fleetState = {activePlanetId:1,reductions:{shipyard:{costReductionPct:10}},
            planets:report.planets.map((p,i)=>({id:i+1,name:p.name,spatialLocation:{address:p.coords},
              percent:p.localPct, groundUnits:p.staff, ships:{anode:i+1},shipModels:[structuredClone(model)]}))};
          await import("/assets/useGameStore-yard.js");
        }""", REPORT)

    game_client.portal.call(prepare)
    return page


def test_scan_reads_game_formulas_and_dock_for_every_planet(game_client, game, yard_page):
    page = yard_page
    data = game_client.post(API + "/scan").json()
    report = data["report"]
    assert report["globalPct"] == 10 and report["planets"][1]["localPct"] == 5
    assert report["planets"][1]["staff"] == {"pilote": 14, "soldat": 10}
    assert [p["dock"]["anode"] for p in report["planets"]] == [1, 2, 3]
    assert report["models"][0]["parts"] == MODEL["parts"]
    assert report["models"][0]["crew"] == {"pilote": 3, "soldat": 2}
    assert game_client.get("/api/models").json()["known"] == ["Anode"]
    assert not game.actions()
    # Deux copies du même modèle ne doivent pas donner deux lots différents.
    weapon = "window.fleetState.planets[1].shipModels[0].components.weapon"
    game_client.portal.call(page.evaluate, weapon + ".count=3")
    conflict = game_client.post(API + "/scan")
    assert conflict.status_code == 502
    assert "contradictoires" in conflict.json()["detail"]
    assert game_client.get(API).json() == data
    game_client.portal.call(page.evaluate, weapon + ".count=2")
    game_client.portal.call(page.evaluate, "window.fleetState.planets[1].name='8-50-Concorde'")
    assert game_client.post(API + "/scan").status_code == 502
    assert game_client.get(API).json() == data


def test_scan_counts_only_whole_personnel_and_keeps_unknowns(game_client, game, yard_page):
    game_client.portal.call(yard_page.evaluate, """() => {
      const [first, second, third] = window.fleetState.planets;
      first.groundUnits.soldat = 10.875;
      second.groundUnits.soldat = 0.99;
      delete third.groundUnits.soldat;
    }""")
    response = game_client.post(API + "/scan")
    assert response.status_code == 200, response.text
    planets = response.json()["report"]["planets"]
    assert [p["staff"]["soldat"] for p in planets] == [10, 0, None]
    assert [p["dock"]["anode"] for p in planets] == [1, 2, 3]
    assert not game.actions()


def test_scan_distinguishes_zero_from_conflicting_crew(game_client, game, yard_page):
    crew = "window.fleetState.planets[1].shipModels[0].stats.crewReq"
    game_client.portal.call(yard_page.evaluate, crew + ".technicien=0")
    response = game_client.post(API + "/scan")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["report"]["models"][0]["crew"] == {"pilote": 3, "soldat": 2}
    game_client.portal.call(yard_page.evaluate, crew + ".technicien=1")
    conflict = game_client.post(API + "/scan")
    assert conflict.status_code == 502 and "contradictoires" in conflict.json()["detail"]
    assert game_client.get(API).json() == data
    assert not game.actions()


@pytest.fixture
def yard(game_client, monkeypatch):
    fake_report(game_client.app.state.bot, monkeypatch)
    assert game_client.post(API + "/scan").status_code == 200
    return game_client


def add(client, **extra):
    data = client.get(API).json()
    res = client.put(API, json={"revision": data["revision"], "line": {**LINE, **extra}})
    assert res.status_code == 200, res.text
    return res.json()["queue"][-1]


def run(client):
    feature = next(f for f in FEATURES if f.id == "ships")
    return client.portal.call(feature.run, client.app.state.bot)


def test_failed_scan_identifies_the_step_without_leaking_data(yard, game, monkeypatch):
    add(yard)
    before = yard.get(API).json()
    first, *others = REPORT["planets"]
    invalid = {**first, "staff": {"confidentiel": "valeur-privée"}}
    for raw, reason in [
        (None, "Aucun relevé"),
        (TimeoutError("confidentiel"), "Délai"),
        (BrowserError("confidentiel"), "navigateur"),
        ({**REPORT, "planets": [invalid, *others]}, "planets[0].staff, int_type"),
        ({**REPORT, "models": [{**MODEL, "crew": {"confidentiel": 1.5}}]}, "models[0].crew, int_type"),
        ({**REPORT, "models": [{**MODEL, "cost": [10, 0.1, 0]}]}, "models[0].cost[1], int_type"),
    ]:
        with monkeypatch.context() as patch:
            fake_report(yard.app.state.bot, patch, raw)
            response = yard.post(API + "/scan")
            assert response.status_code == 502 and reason in response.json()["detail"]
            assert "confidentiel" not in response.text and "valeur-privée" not in response.text
            assert yard.get(API).json() == before
    assert not game.actions()


def test_fractional_dock_stops_the_pass_without_changing_the_queue(yard, game, monkeypatch):
    add(yard)
    before = yard.get(API).json()
    first, *others = REPORT["planets"]
    invalid = {**first, "dock": {"confidentiel": 1.2}}
    fake_report(yard.app.state.bot, monkeypatch, {**REPORT, "planets": [invalid, *others]})
    result = run(yard)
    assert "planets[0].dock, int_type" in result and "confidentiel" not in result
    assert yard.get(API).json() == before
    assert not game.actions()


def test_only_live_personnel_can_be_fractional():
    first, *others = REPORT["planets"]
    snapshot = {**first, "dock": {"anode": 2.0}, "staff": {"soldat": 4.99}}
    raw = {**REPORT, "planets": [snapshot, *others]}
    report = YardReport.model_validate(raw, context={"scan": True})
    assert report.planets[0].dock == {"anode": 2}
    assert report.planets[0].staff == {"soldat": 4}
    assert YardReport.model_validate_json(report.model_dump_json()) == report
    with pytest.raises(ValidationError):
        YardReport.model_validate(raw)
    for invalid in [True, -0.5, "12", float("inf"), float("nan"), 2**53]:
        snapshot["staff"]["soldat"] = invalid
        with pytest.raises(ValidationError):
            YardReport.model_validate(raw, context={"scan": True})


def test_only_selected_mode_and_planet_are_used(yard, game):
    add(yard, mode="parts")
    add(yard, planet=EGIDE, qty=1)
    result = run(yard)
    assert "3 lancement(s)" in result
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2), (CONCORDE, "Canon laser", 4)]
    assert _made(game, "ship") == [(EGIDE, "Anode", 1)]
    assert yard.get(API).json()["queue"] == []
    assert "rien à faire" in run(yard)


def test_partial_direct_production_keeps_only_the_balance(yard, game):
    add(yard, planet=STRATE, qty=20)
    run(yard)
    assert _made(game, "ship") == [(STRATE, "Anode", 17)]
    assert yard.get(API).json()["queue"][0]["remaining"] == {"anode": 3}
    yard.app.state.bot.shipper._cooldown.clear()
    game.set_stocks(2, Fer=7.3e6)
    yard.portal.call(yard.app.state.bot._page.reload)
    run(yard)
    assert _made(game, "ship")[-1] == (STRATE, "Anode", 3)
    assert yard.get(API).json()["queue"] == []


def test_partial_parts_and_repeat_do_not_replay_the_first_component(yard, game):
    game.set_stocks(0, Fer=1293)
    add(yard, mode="parts", repeat=True)
    run(yard)
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2), (CONCORDE, "Canon laser", 1)]
    assert yard.get(API).json()["queue"][0]["remaining"] == {"weapon_laser": 3}
    yard.app.state.bot.workshop.parts._cooldown.clear()
    game.set_stocks(0, Fer=5000)
    yard.portal.call(yard.app.state.bot._page.reload)
    run(yard)
    assert _made(game, "component")[-1:] == [(CONCORDE, "Canon laser", 3)]
    assert len(_made(game, "component")) == 3 and not _made(game, "ship")
    assert yard.get(API).json()["queue"][0]["remaining"] == {}


def test_pending_launch_is_held_even_if_cooldown_expires(yard, game, monkeypatch):
    game.reset(no_debit=True)
    monkeypatch.setattr(builder, "CONFIRM_SECONDS", 0.1)
    add(yard)
    assert "vérifier" in run(yard)
    assert yard.get(API).json()["queue"][0]["pending"]
    yard.app.state.bot.shipper._cooldown.clear()
    run(yard)
    assert len(_made(game, "ship")) == 1


@pytest.mark.parametrize("case", ["nouvelle", "existante", "autre_quantité", "autre_planète"])
def test_slow_small_component_needs_a_new_matching_job(yard, game, monkeypatch, case):
    game.reset(slow_build=True)
    bot = yard.app.state.bot
    page = bot._page
    monkeypatch.setattr(quantity_pass, "UNVERIFIABLE_WAIT_SECONDS", 0.1)
    job = {"type": "component", "id": "infra_chasseur", "quantity": 2, "planetId": "p1"}

    async def setup():
        await bot.workshop.parts._open_yard()
        await page.route("**/assets/useGameStore-queue.js",
                         lambda route: route.fulfill(content_type="text/javascript", body=MODULE))
        await page.evaluate("""async planet => {
          window.fleetState = {activePlanetId:planet.id, planets:[planet]};
          await import("/assets/useGameStore-queue.js");
        }""", {"id": "p1", "name": CONCORDE, "spatialLocation": {"address": "Z25 95 16"},
               "activeShipyard": [job] if case == "existante" else [], "constructionQueue": None})

    yard.portal.call(setup)
    launch = quantity_pass.click_launch

    async def delayed(*args):
        await launch(*args)
        if case == "autre_quantité":
            job["quantity"] = 1
        if case == "autre_planète":
            job["planetId"] = "p2"
        await page.evaluate("""job => {
          const planet = window.fleetState.planets[0];
          planet.activeShipyard = [job];
          planet.constructionQueue = [job];
        }""", job)

    monkeypatch.setattr(quantity_pass, "click_launch", delayed)
    add(yard, mode="parts", model="autre")
    run(yard)
    queue = yard.get(API).json()["queue"]
    if case == "nouvelle":
        assert not queue
    else:
        assert queue[0]["pending"] == "2 × Chasseur"
    assert _made(game, "component") == [(CONCORDE, "Chasseur", 2)]
    assert not _made(game, "ship")


def test_invalid_or_stale_changes_and_foreign_origins_are_rejected(yard, game, monkeypatch):
    data = yard.get(API).json()
    body = {"revision": data["revision"], "line": LINE}
    headers = {"Origin": "https://example.org"}
    assert yard.post(API + "/scan", headers=headers).status_code == 403
    assert yard.put(API, headers=headers, json=body).status_code == 403
    for extra in ({"mode": "assembly"}, {"qty": 0}, {"qty": True}, {"qty": 1.2}, {"parts": {}}):
        assert yard.put(API, json={**body, "line": {**LINE, **extra}}).status_code == 422
    for extra in ({"model": "inconnu"}, {"planet": "inconnue"}, {"mode": "parts", "qty": 10**9}):
        assert yard.put(API, json={**body, "line": {**LINE, **extra}}).status_code == 409
    add(yard)
    assert yard.put(API, json=body).status_code == 409
    bot = yard.app.state.bot
    bot._manual = True
    assert yard.post(API + "/scan").status_code == 409
    assert "interrompu" in run(yard)
    bot._manual = False
    fake_report(bot, monkeypatch, {**REPORT, "models": [{**MODEL, "parts": {"infra_chasseur": 1}}]})
    assert "à vérifier" in run(yard)
    assert yard.get(API).json()["queue"][0]["stale"]
    assert not game.actions()


def test_save_progress_and_separate_accounts(tmp_path):
    store = WorkshopStore(str(tmp_path))
    data = store.read("univers-a")
    data.report = YardReport.model_validate(REPORT)
    data.change(Change(revision=0, line=LINE))
    data.queue[0].remaining = {"anode": 1}
    store.save("univers-a", data)
    assert not store.read("univers-b").queue
    assert WorkshopStore(str(tmp_path)).read("univers-a") == data


def test_repeat_gives_the_next_order_a_turn_and_stops_when_empty(yard, game):
    repeat = add(yard, qty=1, repeat=True)
    once = add(yard, qty=3)
    yard.put("/api/features/ships", json={"enabled": True, "min_minutes": 1, "max_minutes": 2}).raise_for_status()
    run(yard)
    assert _made(game, "ship") == [(CONCORDE, "Anode", 1)]
    data = yard.get(API).json()
    assert [row["id"] for row in data["queue"]] == [once["id"], repeat["id"]]
    yard.app.state.bot.shipper._cooldown.clear()
    run(yard)
    assert _made(game, "ship")[-1] == (CONCORDE, "Anode", 3)
    data = yard.get(API).json()
    assert data["queue"] == [repeat]
    yard.put(API, json={"revision": data["revision"], "id": repeat["id"], "line": LINE}).raise_for_status()
    yard.app.state.bot.shipper._cooldown.clear()
    run(yard)
    assert not yard.app.state.bot.scheduler.store.get("ships")["enabled"]


def test_reloading_pending_click_and_rejecting_corrupt_progress(tmp_path):
    store = WorkshopStore(str(tmp_path))
    data = store.read("univers-a")
    data.report = YardReport.model_validate(REPORT)
    data.change(Change(revision=0, line={**LINE, "mode": "parts"}))
    data.queue[0].pending = "1 × Chasseur"
    store.save("univers-a", data)
    loaded = WorkshopStore(str(tmp_path)).read("univers-a")
    assert loaded.queue[0].pending == "1 × Chasseur"
    with pytest.raises(ValueError, match="entamé"):
        loaded.change(Change(revision=loaded.revision, line=LINE, id=loaded.queue[0].id))
    path, = tmp_path.glob("shipbuilding-*.json")
    loaded.queue[0].remaining = {"weapon_laser": 5}
    path.write_text(loaded.model_dump_json(), encoding="utf-8")
    with pytest.raises(OSError, match="conservé"):
        WorkshopStore(str(tmp_path)).read("univers-a")
    assert path.read_text(encoding="utf-8") == loaded.model_dump_json()


def test_old_lists_are_not_executed_when_the_new_queue_is_empty(yard, game):
    for endpoint, item in [("ships", "Anode"), ("components", "chasseur")]:
        line = {"item": item, "mode": "fixed", "amount": 1, "planets": [CONCORDE]}
        yard.put("/api/" + endpoint, json={"queue": [line]}).raise_for_status()
    assert "rien à faire" in run(yard)
    assert not game.actions()

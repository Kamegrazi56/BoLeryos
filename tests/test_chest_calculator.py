"""Scan sur un faux jeu et partage du budget entre les trois ressources."""

import asyncio
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from playwright.async_api import async_playwright

from app.chest_calculator import SCAN, Snapshot, Triple, install_chests, plan, possible


def test_scan_and_shared_limits() -> None:
    scan = asyncio.run(fake_game_scan())
    assert scan.planet == "Colonie"
    assert scan.limits == {24: 0, 6: 1}
    funded = plan(scan, (11, 6, 1))
    assert funded["possible"] and funded["cost"] == 2
    assert funded["uses"][1] == [0, 1, 0]
    assert funded["buys"] == [[0, 0, 1], [0, 0, 0], [0, 0, 0], [0, 0, 0]]
    assert funded["missing"] == [0, 0, 0]
    short = plan(scan, (11, 6, 2))
    assert short["additional"] == 2 and short["missing"] == [0, 0, 1]
    assert not possible(scan, (11, 6, 2))
    assert possible(scan, (0, 0, 101)) is False
    scan.echoes = 202
    assert possible(scan, (0, 0, 101)) is None


async def fake_game_scan(workshop: bool = False) -> Snapshot | dict:
    modules = {
        "src-BmnnFR_r.js": """
          export const Ir = () => ({resourceChest:{effective24h:{fer:24,cristal:24,ether:24}}});
          const gain = n => ({fer:n,cristal:n,ether:n});
          export const Pr = () => gain(1), Fr = () => gain(6);
        """,
        "src-DGkA_acb.js": "export const qt = p => p.resources, an = () => 100;",
        "useGameStore-kxbyTCPg.js": """
          const dayStart = Math.floor(Date.now()/86400000)*86400000;
          const state = {playerState:{id:1,activePlanetId:2,planets:[{id:2,name:"Colonie",
            buildings:{},resources:{fer:11,cristal:0,ether:0}},
            {id:3,name:"Lune",resources:{fer:77,cristal:42,ether:9}}], inventory:[
            {type:"resource_chest_6h",quantity:20},{type:"resource_chest",quantity:1}],
            resourceChest6hDailyUsage:{opened:19,dayStart},resourceChest24hDailyUsage:{opened:5,dayStart}},
            loadFederationEchoShop:async () => {state.federationEchoShopEchoBalance=2;
              state.federationEchoShopCatalog={resources:[1,6,12,24].map(hours => ({hours,echoCost:2*hours}))};}};
          export const n = {getState:() => state};
        """,
    }
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox"])
        page = await browser.new_page()
        async def serve(route):
            name = route.request.url.rsplit("/", 1)[-1]
            if name in modules:
                await route.fulfill(content_type="text/javascript", body=modules[name])
            else:
                await route.fulfill(content_type="text/html", body="<title>Faux jeu</title>")
        await page.route("**/*", serve)
        await page.goto("http://jeu.test/")
        for name in modules:
            await page.evaluate("name => import('/assets/' + name).then(() => null)", name)
        if workshop:
            from app.chest_calculator import workshop_read
            bot = SimpleNamespace(work=asyncio.Lock(), _page=page,
                                  supervisor=SimpleNamespace(game_blocker=lambda: None))
            await page.evaluate("""async () => {
                const store = await import('/assets/useGameStore-kxbyTCPg.js');
                delete store.n.getState().playerState.planets;
            }""")
            return await workshop_read(bot)
        return Snapshot.model_validate(await page.evaluate(SCAN))


def test_workshop_reads_owned_chests_without_planets() -> None:
    data = asyncio.run(fake_game_scan(workshop=True))
    assert "planets" not in data and "stocks" not in data
    assert data["limits"] == {6: 1, 24: 0}
    assert data["inventory"] == dict(h1=0, h6=20, h12=0, h24=1)
    assert data["echoes"] == 2 and data["offers"][6].gains == (6, 6, 6)


def test_recalculate_uses_latest_read() -> None:
    asyncio.run(check_overlapping_scans())


async def check_overlapping_scans() -> None:
    snapshot = await fake_game_scan()
    readings = [snapshot.model_copy(update={"planet": name}) for name in ("A", "B")]
    read = AsyncMock(side_effect=readings)
    bot = SimpleNamespace(work=asyncio.Lock(), _page=SimpleNamespace(evaluate=read),
                          supervisor=SimpleNamespace(game_blocker=lambda: None))
    app = FastAPI()
    install_chests(app, bot, lambda request: None)
    started, release = Event(), Event()

    def delayed_plan(scan: Snapshot, target: Triple) -> dict:
        if scan.planet == "A":
            started.set()
            assert release.wait(5)
        return plan(scan, target)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        async def post(action: str) -> str:
            result = await client.post(f"/api/tools/chests/{action}", json={"resources": [11, 6, 1]})
            result.raise_for_status()
            return result.json()["planet"]

        with patch("app.chest_calculator.plan", delayed_plan):
            first = asyncio.create_task(post("scan"))
            try:
                assert await asyncio.to_thread(started.wait, 5)
                assert await post("scan") == "B"
            finally:
                release.set()
            assert await first == "A"
            assert await post("calculate") == "B"
            assert read.await_count == 2


def test_workshop_minimizes_echoes_for_all_targets() -> None:
    from app.chest_calculator import WorkshopPlan, workshop_plan

    data = WorkshopPlan.model_validate(dict(
        stocks=[11, 0, 0], resources=[12, 0, 0], capacities=[100]*3, echoes=30,
        offers=[dict(hours=h, cost=c, gains=[h]*3, usable=0)
                for h, c in ((1, 2), (6, 8), (12, 15), (24, 30))],
    ))
    result = workshop_plan(data)
    assert result["cost"] == 2 and result["buys"][0] == [1, 0, 0]
    data.resources = (18, 1, 0)
    result = workshop_plan(data)
    assert result["cost"] == 12 and result["missing"] == [0, 0, 0]


def test_daily_limits_only_apply_to_owned_chests() -> None:
    from app.chest_calculator import WorkshopPlan, workshop_plan

    for hours, limit in ((6, 20), (24, 5)):
        for remaining in (99, 0):
            count = min(limit, remaining)
            goal = (count + limit + 1) * hours
            data = WorkshopPlan.model_validate(dict(
                stocks=[0]*3, resources=[goal, 0, 0], capacities=[goal]*3, echoes=limit + 1,
                offers=[dict(hours=h, cost=1, gains=[h if h == hours else 0]*3,
                             usable=remaining if h == hours else 0) for h in (1, 6, 12, 24)],
            ))
            result = workshop_plan(data)
            assert result["possible"]
            assert sum(sum(row) for row in result["uses"]) == count
            assert result["cost"] == limit + 1

"""Relevés de fret sur un faux jeu, sans lancement de production."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI
from playwright.async_api import Page, async_playwright, expect

from app.freight import install_freight
from app.transporter import TransportPass

STATIC = Path(__file__).parents[1] / "app" / "static"
CARDS = """<main>
<div><h3>Petit Transporteur</h3><span>FRET</span><span>10</span></div>
<div><h3>Grand Transporteur</h3><span>FRET</span><span>120 000</span></div>
<div><h3>Recycleur I</h3><span>FRET</span><span>20</span></div>
<div><h3>Recycleur II</h3><span>FRET</span><span>45 000</span></div>
</main>"""


async def check_inputs(page: Page) -> None:
    await expect(page.locator("button[role=tab]")).to_have_count(6)
    for tab, expected in (("recyclage", "0,045"), ("fretpillier", "0,12")):
        await page.locator("#tab-manuel-" + tab).click()
        panel = page.locator("#panel-manuel-" + tab)
        await panel.get_by_text("Scanner et enregistrer").click()
        inputs = panel.locator("input[inputmode=decimal]")
        await expect(inputs.first).to_have_value(expected)
        await inputs.nth(1).fill("0.180001")
        if tab == "recyclage":
            await panel.get_by_text("Calculer", exact=True).click()
            await expect(panel.get_by_text("5", exact=True)).to_be_visible()
            await expect(panel.get_by_text("0,180001 M", exact=True)).to_be_visible()
            await expect(panel.get_by_text("0,045 M", exact=True)).to_be_visible()
        else:
            await panel.locator("input[type=checkbox]").first.check()
            await expect(panel.get_by_text("2", exact=True)).to_be_visible()
            await expect(panel.get_by_text("0,13500075 M", exact=True).first).to_be_visible()
            await panel.locator("input[type=checkbox]").last.check()
            await expect(panel.get_by_text("1", exact=True)).to_be_visible()
        await page.reload()
        await expect(inputs.first).to_have_value(expected)


async def check_manual_millions(page: Page) -> None:
    await page.locator("#tab-manuel-recyclage").click()
    panel = page.locator("#panel-manuel-recyclage")
    capacity = panel.get_by_label("Fret unitaire du Recycleur II (millions)")
    await capacity.fill("1,5")
    await panel.get_by_text("Enregistrer la saisie").click()
    assert await page.evaluate("localStorage.getItem('fret:kael:recycleur-ii')") == "1500000"
    await page.reload()
    await expect(capacity).to_have_value("1,5")
    await panel.get_by_label("Fer (millions)").fill("0,1")
    await panel.get_by_label("Cristal (millions)").fill("0.2")
    ether = panel.get_by_label("Éther (millions)")
    await ether.fill("2,7")
    await panel.get_by_text("Calculer", exact=True).click()
    await expect(panel.get_by_text("3 M", exact=True)).to_be_visible()
    await expect(panel.get_by_text("2", exact=True)).to_be_visible()
    await ether.fill("2,700001")
    await panel.get_by_text("Calculer", exact=True).click()
    await expect(panel.get_by_text("3", exact=True)).to_be_visible()
    await ether.fill("0,0000001")
    await expect(ether).to_have_attribute("aria-invalid", "true")
    await expect(panel.get_by_text("Recycleurs à envoyer", exact=True)).to_have_count(0)


async def scenario() -> None:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox"])
        game = await browser.new_page()
        await game.route("**/*", lambda route: route.fulfill(content_type="text/html", body=CARDS))
        await game.goto("http://jeu.test/game/kael/home")
        bot = SimpleNamespace(_page=game, work=asyncio.Lock(), supervisor=SimpleNamespace(game_blocker=lambda: None))
        bot._settings = SimpleNamespace(data_dir=None)
        bot.explorations = None
        bot.transporter = TransportPass(bot)
        app = FastAPI()
        install_freight(app, bot, lambda request: None)
        page = await browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot.test") as client:
            async def serve(route):
                path = route.request.url.removeprefix("http://bot.test")
                if path.startswith("/api/i/kael/tools/freight/"):
                    result = await client.post(path.replace("/i/kael", ""))
                    return await route.fulfill(status=result.status_code, json=result.json())
                if path.startswith("/static/"):
                    return await route.fulfill(path=STATIC / path.split("?")[0][8:])
                return await route.fulfill(content_type="text/html", body=html)

            html = (STATIC / "outils.html").read_text().split('<script src="/static/instance.js">')[0]
            html += """<script>window.Instance={current:()=>"kael",
                fetchAs:(id,url,init)=>fetch(url.replace("/api/","/api/i/"+id+"/"),init)}</script>
                <script src="/static/atelier-navigation.js"></script><script src="/static/side-tabs.js"></script>"""
            await page.route("**/*", serve)
            await page.goto("http://bot.test/outils")
            await check_inputs(page)
            assert game.url.endswith("/game/kael/specialized")
            async with bot.work:
                await page.get_by_text("Scanner et enregistrer").click()
                await expect(page.get_by_text("Une opération est en cours.", exact=False)).to_be_visible()
                await expect(page.get_by_label("Fret unitaire du Grand Transporteur")).to_have_value("0,12")
            await check_manual_millions(page)
            await page.locator("#tab-manuel-concepteur").click()
            await expect(page.locator("#panel-manuel-concepteur select").first).to_be_visible()
            for label in ("Optimisation par caractéristiques", "Optimisation par budget ressources",
                          "Classement par critère", "Composants manuels"):
                await page.get_by_role("button", name=label, exact=True).click()
            assert not errors, errors
        await browser.close()


def test_freight_tools() -> None:
    asyncio.run(scenario())

"""Fermeture des annonces du jeu sans modifier les choix du joueur ni toucher aux autres fenêtres."""

import asyncio

from fastapi.testclient import TestClient
from playwright.async_api import Page, async_playwright
from pytest import MonkeyPatch

from app import human, interruptions
from app.config import Settings
from tests.conftest import GameHandle

DEVLOG_NAME = "Journal de développement"

STEAM_NAME = "Annonce Steam"
PACKS_NAME = "Annonce des packs expirés"
PACKS_PAGE = """
<button id="target" onclick="window.hits = (window.hits || 0) + 1">Cible</button>
<div id="packs" role="dialog" aria-label="Vos packs sont arrivés à leur terme"
     style="position:fixed;inset:0;background:#000a;z-index:98">
  <button aria-label="Fermer la transmission" onclick="document.getElementById('packs').remove()">x</button>
  <button id="renew" onclick="window.renewed = true">RÉACTIVER MES PACKS</button>
</div>
"""

STEAM_PAGE = """
<button id="target" onclick="window.hits = (window.hits || 0) + 1">Cible</button>
<div id="steam" role="dialog" aria-label="Votre empire vous accompagne sur Steam"
     style="position:fixed;inset:0;background:#000a;z-index:98">
  <button aria-label="Fermer la transmission" onclick="document.getElementById('steam').remove()">x</button>
</div>
"""

PAGE = """
<button id="target" onclick="window.hits = (window.hits || 0) + 1">Cible</button>
<div id="devlog" role="dialog" aria-modal="true" aria-label="Devlog d’Aleryos"
     style="position:fixed;inset:0;background:#000a;z-index:99">
  <button aria-label="Fermer" onclick="document.getElementById('devlog').remove()">x</button>
</div>
<div id="nav" role="dialog" aria-label="Navigation" hidden>
  <button aria-label="Fermer" onclick="document.getElementById('nav').remove()">x</button>
</div>
<div id="confirm" role="dialog" aria-modal="true" aria-label="Confirmer l'action" style="position:fixed;top:0;right:0">
  <button aria-label="Fermer" onclick="document.getElementById('confirm').remove()">x</button>
</div>
"""


def _run(settings, scenario, html: str = PAGE):
    """Lance Chromium sur la page de test et exécute `scenario(page, closed)` ; `closed` liste les fermetures notées."""

    async def main():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=settings.chromium_path, args=["--no-sandbox"])
            try:
                page = await browser.new_page()
                await page.set_content(html)
                closed: list[str] = []
                await interruptions.install(page, closed.append)
                return await scenario(page, closed)
            finally:
                await browser.close()

    return asyncio.run(main())


def test_dismiss_closes_devlog_and_reports_it(settings):
    async def scenario(page, closed):
        names = await interruptions.dismiss(page)
        return names, closed, await page.locator("#devlog").count()

    names, closed, remaining = _run(settings, scenario)
    assert names == [DEVLOG_NAME]
    assert closed == [DEVLOG_NAME]
    assert remaining == 0


def test_dismiss_leaves_other_dialogs_alone(settings):
    async def scenario(page, closed):
        await interruptions.dismiss(page)
        return await page.locator("#nav").count(), await page.locator("#confirm").count()

    nav, confirm = _run(settings, scenario)
    assert nav == 1  # panneau « Navigation » caché du jeu : jamais fermé
    assert confirm == 1  # autre fenêtre modale : jamais fermée


def test_dismiss_without_dialog_does_nothing(settings):
    async def scenario(page, closed):
        await interruptions.dismiss(page)
        return await interruptions.dismiss(page), closed

    names, closed = _run(settings, scenario)
    assert names == []
    assert closed == [DEVLOG_NAME]  # la première passe l'a fermée, la seconde ne signale rien de plus


def test_human_click_closes_devlog_before_clicking(settings):
    async def scenario(page, closed):
        await human.click(page, page.locator("#target"), settings)
        return await page.evaluate("window.hits || 0"), closed

    hits, closed = _run(settings, scenario)
    assert hits == 1  # sans la fermeture, la fenêtre aurait reçu le clic
    assert closed == [DEVLOG_NAME]


def test_locator_handler_closes_devlog_that_blocks_a_click(settings):
    async def scenario(page, closed):
        await page.locator("#target").click(timeout=10_000)
        return await page.evaluate("window.hits || 0"), closed

    hits, closed = _run(settings, scenario)
    assert hits == 1
    assert closed == [DEVLOG_NAME]


def test_dismiss_never_raises_on_closed_page(settings):
    async def scenario(page, closed):
        await page.close()
        return await interruptions.dismiss(page)

    assert _run(settings, scenario) == []


def test_human_click_closes_the_steam_announcement_before_clicking(settings):
    async def scenario(page, closed):
        await human.click(page, page.locator("#target"), settings)
        return await page.evaluate("window.hits || 0"), closed

    hits, closed = _run(settings, scenario, STEAM_PAGE)
    assert hits == 1  # sans la fermeture, l'annonce aurait reçu le clic
    assert closed == [STEAM_NAME]


def test_human_click_closes_the_expired_packs_announcement_without_renewing(settings):
    async def scenario(page, closed):
        await human.click(page, page.locator("#target"), settings)
        return await page.evaluate("[window.hits || 0, !!window.renewed]"), closed

    (hits, renewed), closed = _run(settings, scenario, PACKS_PAGE)
    assert hits == 1 and not renewed  # fermée par la croix : le bouton d'achat n'est jamais touché
    assert closed == [PACKS_NAME]


PUSH_PROMPT = """
<aside class="push-notification-prompt" aria-label="Invitation à activer les notifications" aria-busy="false"
       style="position:fixed;right:20px;bottom:60px">
  <p>Gardez le contact avec Kael</p>
  <button onclick="window.activated = true">Activer les notifications</button>
  <button id="later" style="text-transform:uppercase" onclick="this.closest('aside').remove()">
    <span>Plus tard</span>
  </button>
  <button onclick="window.settingsOpened = true">Choisir mes alertes</button>
</aside>
"""


def test_notification_prompt_only_defers_the_invitation(settings: Settings) -> None:
    other = """
    <div aria-label="Nouvelle vague détectée">
      <button onclick="window.wave = true">Plus tard</button>
    </div>
    """

    async def scenario(page: Page, closed: list[str]) -> None:
        await asyncio.gather(interruptions.dismiss(page), interruptions.dismiss(page))
        assert await page.locator("aside").count() == 0
        assert closed == ["Invitation à activer les notifications"]
        assert not await page.evaluate("!!(window.activated || window.settingsOpened || window.wave)")

    _run(settings, scenario, other + PUSH_PROMPT)


def test_notification_prompt_never_guesses_or_blocks_an_action(settings: Settings) -> None:
    target = '<button id="target" onclick="window.hit = true">Cible</button>'

    async def scenario(page: Page, closed: list[str]) -> None:
        await page.evaluate("document.getElementById('later').disabled = true")
        await page.locator("#target").click(timeout=3000)
        assert await page.evaluate("window.hit")
        await page.evaluate("""() => {
          const button = document.getElementById('later');
          button.disabled = false;
          button.textContent = 'Plus tard pour toutes les alertes';
        }""")
        assert await interruptions.dismiss(page) == []
        await page.evaluate("document.getElementById('later').remove()")
        assert await interruptions.dismiss(page) == []
        assert not await page.evaluate("!!(window.activated || window.settingsOpened)")
        assert not closed

    _run(settings, scenario, target + PUSH_PROMPT)


def test_notification_prompt_waits_until_reachable(settings: Settings) -> None:
    cover = '<div id="cover" style="position:fixed;inset:0;z-index:5" onclick="window.hit = true"></div>'

    async def scenario(page: Page, closed: list[str]) -> None:
        assert await interruptions.dismiss(page) == []
        assert not await page.evaluate("window.hit")
        await page.evaluate("""() => {
          document.querySelector('aside').setAttribute('aria-busy', 'true');
          document.getElementById('cover').remove();
        }""")
        assert await interruptions.dismiss(page) == []
        assert not closed
        await page.evaluate("document.querySelector('aside').setAttribute('aria-busy', 'false')")
        assert await interruptions.dismiss(page) == ["Invitation à activer les notifications"]

    _run(settings, scenario, PUSH_PROMPT + cover)


def test_notification_prompt_returns_while_bot_is_idle(game_client: TestClient, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(interruptions, "WATCH_INTERVAL_S", 0.05)
    bot = game_client.app.state.bot

    async def scenario() -> None:
        for expected in (1, 2):
            await bot._page.evaluate("html => document.body.insertAdjacentHTML('beforeend', html)", PUSH_PROMPT)
            async with asyncio.timeout(4):
                while sum("Invitation à activer les notifications" in entry["msg"] for entry in bot.logs()) < expected:
                    await asyncio.sleep(0.05)
            assert await bot._page.locator(".push-notification-prompt").count() == 0
        assert not await bot._page.evaluate("!!(window.activated || window.settingsOpened)")

    game_client.portal.call(scenario)
    assert sum("Invitation à activer les notifications" in entry["msg"] for entry in bot.logs()) == 2


def test_notification_prompt_is_closed_before_scrolling_the_map(
    game_client: TestClient, game: GameHandle, monkeypatch: MonkeyPatch,
) -> None:
    game_client.post("/api/planets/scan").raise_for_status()
    game.set_exp(map_page_size=1)
    excavator = game_client.app.state.bot.excavator
    more = excavator._more_objects

    async def read_with_prompt(projection: dict, portions: list) -> list:
        await excavator.page.evaluate("""html => {
          document.body.insertAdjacentHTML('beforeend', html);
          const list = document.querySelector('.continuous-inspector__list');
          list.addEventListener('scroll', () => {
            window.listWasClear = !document.querySelector('.push-notification-prompt');
          }, {once: true});
        }""", PUSH_PROMPT)
        objects = await more(projection, portions)
        assert await excavator.page.evaluate("window.listWasClear")
        return objects

    monkeypatch.setattr(excavator, "_more_objects", read_with_prompt)
    sites = game_client.portal.call(excavator._find_sites, "6-79-Egide")
    assert [s["address"] for s in sites] == ["M58 80 21", "M68 75 95"]
    assert excavator.map_view["pages"] > 1 and not excavator.map_view["truncated"]


CATCHUP_NAME = "Rattrapage galactique"
CATCHUP_PAGE = """
<button id="target" onclick="window.hits = (window.hits || 0) + 1">Cible</button>
<div id="catchup" role="dialog" aria-label="Rattrapage galactique"
     style="position:fixed;inset:0;background:#000a;z-index:98">
  <button aria-label="Réduire la fenêtre" onclick="window.reduced = true">-</button>
  <button aria-label="Fermer la transmission" onclick="document.getElementById('catchup').remove()">x</button>
  <button id="launch" onclick="window.launched = true">Lancer le rattrapage</button>
</div>
<div id="confirm" role="dialog" aria-modal="true" aria-label="Confirmer l'action" style="position:fixed;top:0;right:0">
  <button aria-label="Fermer" onclick="document.getElementById('confirm').remove()">x</button>
</div>
"""
STACKED_PAGE = """
<button id="target" onclick="window.hits = (window.hits || 0) + 1">Cible</button>
<div id="a" role="dialog" aria-label="Annonce A" style="position:fixed;inset:0;z-index:97">
  <button aria-label="Fermer la transmission" onclick="document.getElementById('a').remove()">x</button>
</div>
<div id="b" role="dialog" aria-label="Annonce B" style="position:fixed;inset:0;z-index:98">
  <button aria-label="Fermer la transmission" onclick="document.getElementById('b').remove()">x</button>
</div>
"""


def test_unlisted_announcement_is_closed_by_its_cross_only(settings):
    async def scenario(page, closed):
        await human.click(page, page.locator("#target"), settings)
        state = await page.evaluate("[window.hits || 0, !!window.launched, !!window.reduced]")
        return state, closed, await page.locator("#confirm").count()

    (hits, launched, reduced), closed, confirm = _run(settings, scenario, CATCHUP_PAGE)
    assert hits == 1 and not launched and not reduced  # seule la croix est cliquée
    assert closed == [CATCHUP_NAME]
    assert confirm == 1  # une fenêtre sans « Fermer la transmission » reste ouverte


def test_stacked_announcements_are_all_closed(settings):
    async def scenario(page, closed):
        names = await interruptions.dismiss(page)
        return names, await page.locator("[role=dialog]").count()

    names, remaining = _run(settings, scenario, STACKED_PAGE)
    assert sorted(names) == ["Annonce A", "Annonce B"]
    assert remaining == 0


def test_locator_handler_closes_unlisted_announcement_that_blocks_a_click(settings):
    async def scenario(page, closed):
        await page.locator("#target").click(timeout=10_000)
        return await page.evaluate("window.hits || 0"), closed

    hits, closed = _run(settings, scenario, CATCHUP_PAGE)
    assert hits == 1
    assert closed == [CATCHUP_NAME]


# Le clic sur « Modèles » est avalé par une annonce qui surgit juste après lui (vu sur la production, 22/11).
LATE_PACKS_PAGE = """
<button onclick="openModels(this)">Modèles</button>
<script>
function openModels(button) {
  if (!window.shown) {  // 1er clic : l'annonce arrive et le clic est perdu
    window.shown = true;
    document.body.insertAdjacentHTML('beforeend', `
      <div id="packs" role="dialog" aria-label="Vos packs sont arrivés à leur terme"
           style="position:fixed;inset:0;background:#000a;z-index:98">
        <button aria-label="Fermer la transmission" onclick="document.getElementById('packs').remove()">x</button>
      </div>`);
    return;
  }
  document.body.insertAdjacentHTML('beforeend', `
    <div role="dialog" aria-label="Modèles de Flotte"><div><span>Expe</span><span>5 Unités</span>
    <button title="Appliquer le modèle">Appliquer</button><button>Supprimer</button></div></div>`);
}
</script>
"""


def test_models_dialog_is_reopened_when_an_announcement_swallows_the_click(settings):
    from types import SimpleNamespace

    from app.explorer import ExplorationPass

    async def scenario(page, closed):
        bot = SimpleNamespace(_page=page, _settings=settings, supervisor=SimpleNamespace(game_blocker=lambda: None))
        explorer = ExplorationPass.__new__(ExplorationPass)
        explorer.bot = bot
        return await explorer._open_models_dialog(), closed

    rows, closed = _run(settings, scenario, LATE_PACKS_PAGE)
    assert [r["name"] for r in rows] == ["Expe"]
    assert closed == [PACKS_NAME]


# Annonces qui surgissent seules, sans aucune action du bot (la veille de fond doit les fermer).
LATE_ANNOUNCEMENTS_PAGE = """
<button id="target" onclick="window.hits = (window.hits || 0) + 1">Cible</button>
<script>
setTimeout(() => document.body.insertAdjacentHTML('beforeend', `
  <div id="a1" role="dialog" aria-label="Rattrapage galactique" style="position:fixed;inset:0;background:#000a;z-index:98">
    <button aria-label="Fermer la transmission" onclick="document.getElementById('a1').remove()">x</button>
  </div>`), 300);
setTimeout(() => document.body.insertAdjacentHTML('beforeend', `
  <div id="packs" role="dialog" aria-label="Vos packs sont arrivés à leur terme"
       style="position:fixed;inset:0;background:#000a;z-index:98">
    <button aria-label="Fermer la transmission" onclick="document.getElementById('packs').remove()">x</button>
    <button id="renew" onclick="window.renewed = true">RÉACTIVER MES PACKS</button>
  </div>`), 1500);
</script>
"""


def test_background_watch_closes_announcements_appearing_while_the_bot_is_idle(settings, monkeypatch):
    monkeypatch.setattr(interruptions, "WATCH_INTERVAL_S", 0.1)

    async def scenario(page, closed):
        await asyncio.sleep(2.5)  # le bot n'agit pas : seule la veille peut fermer
        return await page.evaluate("document.querySelectorAll('[role=dialog]').length"), closed

    remaining, closed = _run(settings, scenario, LATE_ANNOUNCEMENTS_PAGE)
    assert remaining == 0
    assert closed == ["Rattrapage galactique", PACKS_NAME]


def test_watch_and_action_never_click_twice_on_the_same_announcement(settings, monkeypatch):
    monkeypatch.setattr(interruptions, "WATCH_INTERVAL_S", 0.01)

    async def scenario(page, closed):
        for _ in range(5):
            await asyncio.gather(interruptions.dismiss(page), interruptions.dismiss(page))
        # un clic en trop tomberait sur « Cible » ou sur « Réactiver » placés sous l'annonce
        return await page.evaluate("[window.hits || 0, !!window.renewed]"), closed

    (hits, renewed), closed = _run(settings, scenario, PACKS_PAGE)
    assert (hits, renewed) == (0, False)
    assert closed == [PACKS_NAME]


# --- GRAZI-184 : moins d'échanges avec le navigateur (chacun coûtait ~0,6 s sur un navigateur saturé) ---
PLAIN_PAGE = """
<button id="target" onclick="window.hits = (window.hits || 0) + 1">Cible</button>
<div id="cover" style="position:fixed;top:0;left:0;width:100%;height:100%;z-index:50" hidden></div>
"""


def _count_evaluations(page) -> list[int]:
    """Compte les échanges `page.evaluate` (les `locator.evaluate` n'y passent pas : ils sont comptés à part)."""
    calls = [0]
    original = page.evaluate

    async def counted(*args, **kwargs):
        calls[0] += 1
        return await original(*args, **kwargs)

    page.evaluate = counted
    return calls


def test_dismiss_without_any_dialog_asks_the_page_only_once(settings):
    async def scenario(page, closed):
        calls = _count_evaluations(page)
        names = await interruptions.dismiss(page)
        return names, calls[0]

    names, calls = _run(settings, scenario, PLAIN_PAGE)
    assert names == []
    assert calls == 1  # avant : 5 lectures (4 fenêtres listées + les annonces non listées)


def test_fast_click_is_a_single_exchange_and_does_not_look_for_dialogs(settings, monkeypatch):
    async def scenario(page, closed):
        calls = _count_evaluations(page)

        async def forbidden(_page):
            raise AssertionError("un clic rapide sur un élément atteignable ne cherche pas de fenêtre")

        monkeypatch.setattr(interruptions, "dismiss", forbidden)
        await human.click(page, page.locator("#target"), settings, fast=True)
        return await page.evaluate("window.hits || 0"), calls[0]

    hits, calls = _run(settings, scenario, PLAIN_PAGE)
    assert hits == 1
    assert calls == 1  # seulement la lecture de `hits` ci-dessus : le clic lui-même est passé par `locator.evaluate`


def test_fast_click_falls_back_to_the_normal_click_when_something_covers_the_button(settings, monkeypatch):
    searched: list[bool] = []
    original = interruptions.dismiss

    async def spy(page):
        searched.append(True)
        return await original(page)

    async def scenario(page, closed):
        await page.evaluate("document.getElementById('cover').hidden = false; document.getElementById('cover').onclick = () => { window.covered = true }; 0")
        monkeypatch.setattr(interruptions, "dismiss", spy)
        await human.click(page, page.locator("#target"), settings, fast=True)
        return await page.evaluate("[window.hits || 0, window.covered || false]")

    hits, covered = _run(settings, scenario, PLAIN_PAGE)
    assert searched == [True]  # le clic normal a repris : il ferme d'abord les fenêtres gênantes
    assert hits == 1 and covered is False  # bouton entièrement masqué : activé au clavier (comme avant), la couche n'a reçu aucun clic

"""Quêtes quotidiennes : onglet Missions › Quêtes, automatique et sans réglage.

Structure d'après le code public du jeu (11/12/2026) : section « Quêtes quotidiennes » avec trois compteurs (« N/5 acceptées »,
« N/3 actualisations », « N/2 occupées ») et des cartes (`article`) : titre (h3), état (Disponible, Active, Réussie, Réclamée,
Expirée) et boutons « Accepter » + « Actualiser » (carte disponible) ou « Récupérer » (carte réussie). Limites du jeu : 5 quêtes
acceptées par jour, 3 actualisations par jour, 2 cartes occupées (active ou réussie non récupérée) en même temps.
Le bot récupère ce qui est réussi, accepte les types cochés « Accepter » et actualise les types cochés « Actualiser » (réglages,
`quest_settings` ; par défaut : il accepte ce que ses fonctionnalités activées font avancer et actualise le reste). Il ne touche jamais
aux onglets Missions et Événements ni au reste du jeu.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass

from . import human
from .builder import ConstructionPass
from .planets import GameUiError, Interrupted
from .quest_catalog import doable, kind_of

MISSIONS_PATH = "missions"
PAGE_WAIT_SECONDS = 10.0
ACTION_WAIT_SECONDS = 6.0
GAME_WAIT_SECONDS = 300.0  # hors planning : temps laissé au jeu pour se rouvrir (session gardée, parfois reconnexion)
GAME_POLL_SECONDS = 2.0
AUTO_TIMER_SECONDS = 60.0  # le relevé automatique est vérifié chaque minute ; il ne part qu'une fois par jour
AUTO_RETRY_SECONDS = 600.0  # après un échec, nouvel essai au plus tôt 10 minutes plus tard
MAX_STEPS = 12  # sécurité : 5 acceptations + 3 actualisations + 2 récupérations, avec de la marge
MAX_ACCEPTED, MAX_REROLLS, MAX_OCCUPIED = 5, 3, 2
MARK = "data-bot-quest"

# Lit les compteurs et les cartes (texte seulement). Renvoie null tant que la section n'est pas affichée.
READ_BOARD_JS = """() => {
  const text = (e) => (e.textContent || '').replace(/\\s+/g, ' ').trim();
  const shown = (e) => e.getClientRects().length > 0;
  const section = [...document.querySelectorAll('main section')].find((s) => /^Quêtes quotidiennes$/i.test(s.getAttribute('aria-label') || ''));
  if (!section) return null;
  const counter = (word) => {
    const label = [...section.querySelectorAll('div')].find((e) => !e.children.length && new RegExp('^' + word + '$', 'i').test(text(e)));
    const m = label && label.previousElementSibling ? /^(\\d+)\\s*\\/\\s*(\\d+)$/.exec(text(label.previousElementSibling)) : null;
    return m ? Number(m[1]) : null;
  };
  const cards = [...section.querySelectorAll('article')].map((a) => {
    const status = [...a.querySelectorAll('span')].map(text).find((t) => /^(Active|Disponible|Réclamée|Réussie|Expirée)$/i.test(t)) || '';
    const buttons = [...a.querySelectorAll('button')].filter(shown).map((b) => ({
      label: text(b).replace(/\\s+/g, ' '), disabled: b.disabled || b.getAttribute('aria-disabled') === 'true'}));
    const labelled = (re) => { const e = [...a.querySelectorAll('[aria-label]')].find((x) => re.test(x.getAttribute('aria-label'))); return e ? Number(re.exec(e.getAttribute('aria-label'))[1]) : null; };
    const duration = ([...a.querySelectorAll('span')].map(text).find((t) => /^Durée\\s*:/i.test(t)) || '').replace(/^Durée\\s*:\\s*/i, '');
    return { title: text(a.querySelector('h3') || a), status, buttons, xp: labelled(/^\\+(\\d+)\\s*XP/i), echos: labelled(/^\\+(\\d+)\\s*(?:Échos|ÉCHOS)/i), duration };
  });
  return { accepted: counter('acceptées'), rerolls: counter('actualisations'), occupied: counter('occupées'), cards };
}"""

# Marque le bouton `label` de la carte `index` (aucune action) ; faux si la carte ou le bouton a changé entre-temps.
MARK_BUTTON_JS = """([index, label, attribute]) => {
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  const section = [...document.querySelectorAll('main section')].find((s) => /^Quêtes quotidiennes$/i.test(s.getAttribute('aria-label') || ''));
  const card = section ? [...section.querySelectorAll('article')][index] : null;
  const button = card ? [...card.querySelectorAll('button')].find((b) => b.getClientRects().length && !b.disabled
    && b.getAttribute('aria-disabled') !== 'true' && (b.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase() === label.toLowerCase()) : null;
  if (!button) return false;
  button.setAttribute(attribute, '1');
  return true;
}"""

CLEAR_JS = "(attribute) => document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute))"


@dataclass(frozen=True)
class Action:
    verb: str  # « Récupérer », « Accepter » ou « Actualiser » : le texte exact du bouton
    index: int
    title: str


def _can(card: dict, label: str) -> bool:
    return any(b["label"].casefold() == label.casefold() and not b["disabled"] for b in card["buttons"])


def decide(board: dict, enabled: set[str], method: str, accept: set[str], reroll: set[str]) -> Action | None:
    """La prochaine action utile, ou None quand il n'y a plus rien à faire. Pur : ne touche pas à la page.

    `accept` / `reroll` : clés des types cochés dans les réglages. Un type que le bot sait remplir n'est accepté que si sa
    fonctionnalité est activée (sinon la quête resterait occupée sans avancer) ; un type qu'il ne sait pas remplir, une fois
    coché, est accepté : le joueur s'en charge lui-même."""
    cards = board["cards"]
    for i, card in enumerate(cards):
        if _can(card, "Récupérer"):
            return Action("Récupérer", i, card["title"])
    accepted, rerolls, occupied = board["accepted"], board["rerolls"], board["occupied"]
    if None in (accepted, rerolls, occupied) or accepted >= MAX_ACCEPTED or occupied >= MAX_OCCUPIED:
        return None
    free = [(i, card, kind_of(card["title"])) for i, card in enumerate(cards) if card["status"].casefold() == "disponible"]
    for i, card, kind in free:
        if kind and kind.key in accept and (not kind.features or doable(card["title"], enabled, method)) and _can(card, "Accepter"):
            return Action("Accepter", i, card["title"])
    if rerolls < MAX_REROLLS:
        for i, card, kind in free:
            if kind and kind.key in reroll and _can(card, "Actualiser"):
                return Action("Actualiser", i, card["title"])
    return None


def _signature(board: dict) -> str:
    return repr((board["accepted"], board["rerolls"], board["occupied"], [(c["title"], c["status"]) for c in board["cards"]]))


def summary(board: dict) -> str:
    return f"{board['accepted']}/{MAX_ACCEPTED} acceptées, {board['rerolls']}/{MAX_REROLLS} actualisations, {board['occupied']}/{MAX_OCCUPIED} occupées"


class QuestPass(ConstructionPass):
    """Récupère, accepte et actualise les quêtes quotidiennes selon les fonctionnalités activées du bot."""

    feature_id = "quests"
    _timer: asyncio.Task | None = None
    _retry_at = 0.0
    scanning = False  # relevé manuel en cours : garde la page du jeu ouverte même hors planning (voir `Bot.planning_pause`)

    def _enabled(self) -> set[str]:
        store = self.bot.scheduler.store
        return {f for f in ("excavations", "minings", "explorations", "constructions", "researches", "populations", "ships",
                            "components", "alliance_tokens") if store.get(f)["enabled"]}

    async def run_pass(self) -> str:
        counts = {"Récupérer": 0, "Accepter": 0, "Actualiser": 0}
        try:
            board = await self._open()
            if board is None:
                return "aucune quête quotidienne affichée"
            self.bot.quest_seen.record(board["cards"])
            self.bot.quest_scan_day.mark_today()  # les cartes du jour sont relevées : pas de relevé automatique en plus
            enabled, method = self._enabled(), str(self.bot.explorations.get().get("method", ""))
            for _ in range(MAX_STEPS):
                action = decide(board, enabled, method, self.bot.quest_settings.accepts(), self.bot.quest_settings.rerolls())
                if action is None:
                    break
                board = await self._apply(action, board)
                counts[action.verb] += 1
        except Interrupted as exc:
            return f"interrompu ({exc})"
        except GameUiError as exc:
            self.bot.log(f"Quêtes : {exc}.", "warn", event=True)
            return f"arrêté ({exc})"
        done = [f"{n} {word}" for word, n in (("récupérée(s)", counts["Récupérer"]), ("acceptée(s)", counts["Accepter"]),
                                             ("actualisée(s)", counts["Actualiser"])) if n]
        return ("quêtes : " + ", ".join(done) if done else "rien à faire") + f" ({summary(board)})"

    async def _read(self) -> dict | None:
        board = await self._eval(READ_BOARD_JS)
        return board if board and board["cards"] and None not in (board["accepted"], board["rerolls"], board["occupied"]) else None

    async def _open(self) -> dict | None:
        page = self.page
        await self._goto(MISSIONS_PATH)
        end = time.monotonic() + PAGE_WAIT_SECONDS
        tab = page.get_by_role("tab", name=re.compile(r"^Quêtes", re.I))
        while time.monotonic() < end and not await tab.count():
            await asyncio.sleep(0.25)
        if not await tab.count():
            raise GameUiError("onglet « Quêtes » introuvable")
        if await tab.first.get_attribute("aria-selected") != "true":
            await self._guard()
            await human.click(page, tab.first, self.settings)
        while time.monotonic() < end:
            board = await self._read()
            if board:
                await asyncio.sleep(0.5)  # les boutons arrivent avec les cartes
                return await self._read()
            await asyncio.sleep(0.25)
        return None

    async def _apply(self, action: Action, before: dict) -> dict:
        """Clique le bouton de la carte et attend que le tableau change ; sinon arrête le passage (rien n'est supposé réussi)."""
        page = self.page
        if not await page.evaluate(MARK_BUTTON_JS, [action.index, action.verb, MARK]):
            raise GameUiError(f"bouton « {action.verb} » introuvable sur la carte « {action.title} »")
        try:
            await self._guard()
            await human.click(page, page.locator(f"[{MARK}]").first, self.settings)
        finally:
            await page.evaluate(CLEAR_JS, MARK)
        end = time.monotonic() + ACTION_WAIT_SECONDS
        while time.monotonic() < end:
            board = await self._read()
            if board and _signature(board) != _signature(before):
                self.bot.log(f"Quêtes : « {action.verb} » sur « {action.title} ».", event=True, kind="launch")
                await human.micro(self.settings)
                return board
            await asyncio.sleep(0.25)
        raise GameUiError(f"clic sur « {action.verb} » (« {action.title} ») sans effet visible")

    async def observe(self) -> str:
        """Relevé seul : ouvre Missions › Quêtes, note les cartes (type, gain d'XP, objectif) et ne clique sur aucun bouton d'action."""
        try:
            board = await self._open()
        except Interrupted as exc:
            return f"interrompu ({exc})"
        except GameUiError as exc:
            return f"arrêté ({exc})"
        if board is None:
            return "aucune quête quotidienne affichée"
        new = self.bot.quest_seen.record(board["cards"])
        self.bot.quest_scan_day.mark_today()
        return f"{len(board['cards'])} carte(s) lue(s), {new} nouveauté(s) notée(s)"

    async def scan_now(self) -> str:
        """Relevé demandé par le joueur (bouton) : fonctionne aussi hors planning. Le jeu est rouvert avec la session gardée (jusqu'à
        5 minutes), le relevé est fait en lecture seule, puis le planning referme la page comme avant. Lève `QuestScanRefused` si
        le relevé est impossible (déjà en cours, contrôle manuel, jeu indisponible pour une autre raison que le planning)."""
        bot = self.bot
        if self.scanning:
            raise QuestScanRefused("un relevé des quêtes est déjà en cours")
        if bot._manual:
            raise QuestScanRefused("contrôle manuel activé : le bot n'agit plus")
        if bot.supervisor.game_blocker() and not bot.planning_closed():
            raise QuestScanRefused(bot.supervisor.game_blocker())
        self.scanning = True  # le planning cesse de fermer la page : la supervision la rouvre
        try:
            await self._wait_for_game()
            async with bot.work:
                return await self.observe()
        finally:
            self.scanning = False

    async def _wait_for_game(self) -> None:
        deadline = time.monotonic() + GAME_WAIT_SECONDS
        while self.bot.supervisor.game_blocker():
            if self.bot._manual:
                raise QuestScanRefused("contrôle manuel activé : le bot n'agit plus")
            if time.monotonic() > deadline:
                raise QuestScanRefused("le jeu ne s'est pas rouvert à temps")
            await asyncio.sleep(GAME_POLL_SECONDS)


    # ------------------------------------------------------------------ relevé automatique (une fois par jour UTC, lecture seule)
    def ensure_timer(self) -> None:
        if self._timer is None or self._timer.done():
            self._timer = asyncio.create_task(self._timer_loop())

    async def shutdown(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            await asyncio.gather(self._timer, return_exceptions=True)
            self._timer = None

    async def _timer_loop(self) -> None:
        while True:
            await asyncio.sleep(AUTO_TIMER_SECONDS)
            try:
                await self.auto_tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — le minuteur ne doit jamais s'arrêter sur une erreur imprévue
                self.bot.log(f"Quêtes : erreur du relevé automatique ({type(exc).__name__}).", "error")

    async def auto_tick(self) -> str | None:
        """Relevé du jour, même si la fonctionnalité est désactivée, quand le jeu est ouvert (dans une plage du planning, jamais en
        rouvrant le jeu la nuit). Lecture seule. Renvoie le résultat, ou None si rien n'a été fait."""
        bot = self.bot
        if self.scanning or not bot.quest_scan_day.due() or time.monotonic() < self._retry_at:
            return None
        if bot._manual or bot.supervisor.game_blocker() or bot.planning_pause():
            return None  # jeu fermé, planning fermé ou contrôle manuel : on attend la prochaine ouverture
        try:
            result = await self.scan_now()
        except QuestScanRefused as exc:
            self._retry_at = time.monotonic() + AUTO_RETRY_SECONDS
            bot.log(f"Quêtes : relevé automatique reporté ({exc}).", "warn", event=True)
            return None
        bot.log(f"Quêtes : relevé automatique du jour — {result}.", event=True)
        return result


class QuestScanRefused(Exception):
    """Le relevé manuel des quêtes ne peut pas avoir lieu (raison en clair, pour le joueur)."""

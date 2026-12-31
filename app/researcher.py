"""Recherches : lit le Laboratoire du jeu (onglets Civil / Militaire) et clique sur « Rechercher ».

Dans le jeu, une recherche est payée par UNE planète (celle qui est active) et une seule recherche tourne à la fois.
Un passage (`run_pass`) : ouvre le Laboratoire, active la planète chargée des recherches, lit les cartes, puis prend la
PREMIÈRE ligne de la liste (ordre = priorité) dont le niveau actuel est sous le niveau cible et dont le bouton est actif,
clique UNE fois et vérifie que les ressources ont été débitées. Ensuite, aucune autre recherche n'est tentée avant la fin
de celle-ci : le bot lit l'heure de fin que le jeu affiche (« FILE D'ATTENTE (HH:MM:SS) », voir queue_clock.py) et l'ordonnanceur
repasse à ce moment-là (`next_due`). Si la page ne la donne pas, il se rabat sur la durée de la carte.

Mêmes garde-fous que les constructions : arrêt si le contrôle manuel s'active, désactivation de la fonctionnalité après deux
lancements de suite dont le débit n'a pas pu être confirmé.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from . import human, optimisation_pass
from .builder import COOLDOWN_EXTRA_SECONDS, COOLDOWN_MARGIN, UNCONFIRMED_LIMIT, Card, ConstructionPass
from .economy_state import pending_until
from .numbers import norm
from .planets import GameUiError, Interrupted
from .planning import TIMEZONE
from .queue_clock import read_queue_end
from .researches import RESEARCHES

TAB_SWITCH_SECONDS = 8.0
QUEUE_WAIT_SECONDS = 5.0  # attente de la bannière « FILE D'ATTENTE » après le clic
TARGET_ATTRIBUTE = "data-bot-target"

# Cartes du Laboratoire : un titre (heading) par carte. « Niveau N » = niveau actuel ; coûts = paires (Fer|Cristal|Éther, valeur) ;
# durée = valeur après « Temps de recherche » ; seul un bouton « Rechercher » sans ambiguïté autorise le clic.
_CARDS_JS = """
const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
const KEYS = { fer: 'Fer', cristal: 'Cristal', 'éther': 'Éther' };
const HEADINGS = 'main h1, main h2, main h3, main h4, main h5, main h6';
const ONE_HEADING = 'h1, h2, h3, h4, h5, h6';
function labCards() {
  const out = [];
  for (const h of document.querySelectorAll(HEADINGS)) {
    let card = h;
    while (card.parentElement && card.parentElement.tagName !== 'MAIN' && card.parentElement.querySelectorAll(ONE_HEADING).length === 1) card = card.parentElement;
    if (card !== h) out.push([h, card]);
  }
  return out;
}
function actionButton(card) {
  const matches = [...card.querySelectorAll('button')].filter((b) =>
    b.getClientRects().length && /^Rechercher$/i.test((b.getAttribute('aria-label') || text(b)).trim()));
  return matches.length === 1 ? matches[0] : null;
}
const unavailable = (button) => /insuffisant/i.test(text(button)) || button.matches(':disabled, [aria-disabled="true"]');
"""

READ_LAB_JS = (
    "() => {"
    + _CARDS_JS
    + """
  function resourceCost(label) {
    const term = label.closest('dt');
    let value = (term || label).nextElementSibling;
    // Sur Kael, le message d'accessibilité précède le montant dans le même dd.
    // Si la case manque, ne jamais emprunter la valeur de la ressource suivante.
    if (term && !value?.matches('dd')) return null;
    if (!term && value && /^ressources insuffisantes$/i.test(text(value))) value = value.nextElementSibling;
    if (!value) return null;
    return text(value).replace(/^ressources insuffisantes\\s*/i, '') || null;
  }
  return labCards().map(([h, card]) => {
    const nodes = [...card.querySelectorAll('*')].filter((e) => e.children.length === 0 && text(e) !== '');
    const leaves = nodes.map(text);
    const costs = {};
    let duration = '';
    leaves.forEach((t, i) => {
      if (KEYS[t.toLowerCase()]) costs[KEYS[t.toLowerCase()]] = resourceCost(nodes[i]);
      else if (t.toLowerCase() === 'temps de recherche' && i + 1 < leaves.length) duration = leaves[i + 1];
    });
    const m = /niveau\\s*(\\d+)/i.exec(text(card));
    const bare = leaves.find((t) => /^\\d+$/.test(t));
    const level = m ? Number(m[1]) : (bare === undefined ? null : Number(bare));
    const locked = /verrouill/i.test(text(card));
    const button = actionButton(card);
    const can = !!button && !locked && !unavailable(button);
    const reason = locked ? 'recherche verrouillée' : /ressources insuffisantes/i.test(text(card)) ?
      'ressources insuffisantes selon le jeu' : !button ? 'bouton Rechercher absent ou ambigu' : 'bouton Rechercher grisé';
    return { name: text(h), level, costs, duration, disabled: !can, reason };
  });
}"""
)

# Marque le bouton de la carte voulue (data-bot-target) pour que Playwright clique dessus ; renvoie false si la carte ou le bouton manque.
MARK_BUTTON_JS = (
    "(args) => {"
    + _CARDS_JS
    + """
  const [wanted, attribute] = args;
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\\s+/g, ' ').trim();
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const [h, card] of labCards()) {
    if (norm(text(h)) !== wanted) continue;
    const button = actionButton(card);
    if (!button || unavailable(button) || /verrouill/i.test(text(card))) return false;
    button.setAttribute(attribute, '1');
    return true;
  }
  return false;
}"""
)

CLEAR_MARK_JS = "(attribute) => document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute))"


class ResearchPass(ConstructionPass):
    """Même accès à la page que les constructions (planète active, stocks, garde-fous), autre page du jeu."""

    def __init__(self, bot) -> None:
        super().__init__(bot)
        self._busy_until = 0.0  # fin présumée de la recherche en cours (horloge monotone)
        self._queue_end: float | None = None  # fin de la recherche en cours, lue sur le jeu ou estimée (heure réelle)
        self._labels = {r.id: r.label for r in RESEARCHES}
        self._tabs = {r.id: r.tab for r in RESEARCHES}
        self._tab_names = {tab: {norm(r.label) for r in RESEARCHES if r.tab == tab} for tab in ("Civil", "Militaire")}

    # ------------------------------------------------------------------ lecture
    async def _read_lab(self) -> dict[str, Card]:
        return {norm(r["name"]): Card(r) for r in await self._eval(READ_LAB_JS)}

    async def _open_lab(self) -> None:
        page = self.page
        if page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] != "tech":
            await self._guard()
            root = page.url.split("/game/")[0] + "/game/" + page.url.split("/game/")[1].split("/")[0]
            await page.goto(f"{root}/tech", wait_until="domcontentloaded", timeout=30_000)
        for _ in range(40):
            if await self._eval(READ_LAB_JS):
                return
            await asyncio.sleep(0.25)
        raise GameUiError("la page « Laboratoire » ne s'affiche pas")

    async def _read_tab(self, tab: str) -> dict[str, Card]:
        """Cartes de l'onglet demandé (Civil ou Militaire) : clique sur l'onglet si ce n'est pas celui affiché."""
        wanted = self._tab_names[tab]
        cards = await self._read_lab()
        if wanted & cards.keys():
            return cards
        button = self.page.get_by_role("tab", name=tab, exact=True)
        if not await button.count():
            raise GameUiError(f"onglet « {tab} » introuvable")
        await self._guard()
        await human.click(self.page, button.first, self.settings)
        end = time.monotonic() + TAB_SWITCH_SECONDS
        while time.monotonic() < end:
            cards = await self._read_lab()
            if wanted & cards.keys():
                return cards
            await asyncio.sleep(0.25)
        raise GameUiError(f"l'onglet « {tab} » ne s'affiche pas")

    # ------------------------------------------------------------------ un passage
    async def run_pass(self) -> str:
        if optimisation_pass.automatic(self.bot, "researches"):
            return await optimisation_pass.run(self.bot, "researches")
        settings = self.bot.researches.get()
        if not settings["queue"]:
            return "aucune ligne de recherche réglée, rien à faire"
        planet = settings["planet"]
        if optimisation_pass.reserved(self.bot, planet):
            return "ressources réservées à un ordre ponctuel"
        if not planet:
            return "aucune planète chargée des recherches : choisissez-la (Réglages › Recherches)"
        remaining = self._busy_until - time.monotonic()
        if remaining > 0:
            return f"une recherche est en cours (encore environ {int(remaining // 60) + 1} min), rien à lancer"
        try:
            fresh = await self._refresh_inventory()
            queue = self._pending_research(settings["queue"], fresh)
            launched = await self._attempt(planet, queue) if queue and self._busy_until <= time.monotonic() else None
        except Interrupted as exc:
            return f"interrompu ({exc})"
        except GameUiError as exc:
            self.bot.log(f"Recherches : {exc}.", "warn", event=True, kind="failure")
            return f"arrêté ({exc})"
        if launched is None and self._busy_until > time.monotonic():
            remaining = self._busy_until - time.monotonic()
            return f"une recherche est en cours (encore environ {int(remaining // 60) + 1} min), rien à lancer"
        return launched or "rien à lancer (recherches de la liste terminées, verrouillées ou trop chères)"

    def _pending_research(self, queue: list[dict], fresh: list[dict] | None) -> list[dict]:
        """Les niveaux sont communs à l'empire. Une recherche en cours ne vaut pas un niveau acquis."""
        if not fresh or self.bot.engine.kind != "hybrid":
            return queue
        now = time.time()
        if end := max((pending_until(row, "tech", now) or 0 for row in fresh), default=0):
            self._set_busy(end)
        tech = self.bot.inventory.get()["researches"]
        finished = [(ln["research"], ln["level"]) for ln in queue if tech.get(ln["research"], -1) >= ln["level"]]
        self._record_finished(queue, finished)
        return [ln for ln in queue if (ln["research"], ln["level"]) not in finished]

    # ------------------------------------------------------------------ minuteur : fin de la recherche en cours
    def _set_busy(self, end: float) -> None:
        """Retient la fin de la recherche en cours (heure réelle) : le prochain passage est utile à ce moment-là."""
        self._queue_end = end
        self._busy_until = time.monotonic() + max(0.0, end - time.time())

    async def _learn_end(self) -> None:
        """Heure de fin donnée par le jeu pour la recherche qu'on vient de lancer (la bannière peut s'afficher un instant plus tard)."""
        limit = time.monotonic() + QUEUE_WAIT_SECONDS
        while True:
            found = await read_queue_end(self.page)
            if found is not None:
                self._set_busy(found)
                self.bot.log(f"Recherche : fin prévue à {datetime.fromtimestamp(found, TIMEZONE):%H:%M:%S} (heure donnée par le jeu).", event=True)
                return
            if time.monotonic() >= limit:
                return  # l'estimation faite au clic reste valable
            await asyncio.sleep(0.4)

    def _clear_busy(self) -> None:
        self._queue_end, self._busy_until = None, 0.0

    def next_due(self) -> float | None:
        """Heure (epoch) de la fin de la recherche en cours ; None : aucune recherche suivie (le minuteur du joueur s'applique)."""
        return self._queue_end if self._queue_end is not None and self._queue_end > time.time() else None

    def needs_loop(self) -> bool:
        """Vrai tant qu'on ne sait pas à quelle heure agir : sans recherche en cours, le minuteur du joueur sert de contrôle."""
        return self.next_due() is None

    async def _attempt(self, planet: str, queue: list[dict]) -> str | None:
        """Retourne « Technologie Laser niveau 23 sur Egide » si une recherche est lancée, sinon None."""
        await self._open_lab()
        await self._select_planet(planet)
        await self._settle(planet)
        end = await read_queue_end(self.page)
        if end is not None:  # le jeu montre « FILE D'ATTENTE (heure) » : une recherche tourne, on attend sa fin
            self._set_busy(end)
            return None
        self._clear_busy()  # plus de file affichée : la recherche suivie (si elle l'était) est finie
        tabs: list[str] = []
        for line in queue:
            tab = self._tabs[line["research"]]
            if tab not in tabs:
                tabs.append(tab)
        found: dict[str, tuple[str, Card]] = {}
        for tab in tabs:
            for key, card in (await self._read_tab(tab)).items():
                if key in self._tab_names[tab]:
                    found[key] = (tab, card)
        finished = [
            (ln["research"], ln["level"])
            for ln in queue
            if (e := found.get(norm(self._labels[ln["research"]]))) is not None and e[1].level is not None and e[1].level >= ln["level"]
        ]
        self._record_finished(queue, finished)
        queue = [ln for ln in queue if (ln["research"], ln["level"]) not in set(finished)]
        for line in queue:  # ordre de la liste = priorité
            label = self._labels[line["research"]]
            entry = found.get(norm(label))
            if entry is None:
                self.bot.log(f"Recherche sur {planet} — carte {label} introuvable.", event=True)
                continue
            tab, card = entry
            if card.level is None:
                self.bot.log(f"{label} sur {planet} — niveau de recherche illisible.", event=True)
            elif card.disabled and card.level < line["level"]:
                await self._blocked_card(planet, label, card.costs, card.reason)
            if card.level is None or card.level >= line["level"] or card.disabled:
                continue
            return await self._launch_research(planet, label, tab, card, line.get("pilot"))
        return None

    def _record_finished(self, queue: list[dict], finished: list[tuple[str, int]]) -> None:
        for research, level in self._drop_finished(queue, finished):
            self.bot.log(f"Recherche : {self._labels[research]} a atteint le niveau {level}, ligne retirée de la liste.", event=True, kind="launch")

    def _drop_finished(self, queue: list[dict], finished: list[tuple[str, int]]) -> list:
        if not finished or any(line.get("pilot") for line in queue):
            return []
        return self.bot.researches.drop(finished)

    # ------------------------------------------------------------------ lancement
    async def _click_research(self, label: str) -> None:
        page = self.page
        await self._guard()
        if not await page.evaluate(MARK_BUTTON_JS, [norm(label), TARGET_ATTRIBUTE]):
            raise GameUiError(f"bouton de recherche de {label} introuvable ou inactif")
        try:
            await human.click(page, page.locator(f"[{TARGET_ATTRIBUTE}]").first, self.settings)
        finally:
            await page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)

    async def _launch_research(self, planet: str, label: str, tab: str, card: Card,
                               pilot: optimisation_pass.Payment | None = None) -> str:
        await self._read_tab(tab)  # l'onglet de la recherche doit être celui affiché
        before = await self._stocks()
        await human.think(self.settings)
        if pilot:
            await pilot.verify(self)
        elif optimisation_pass.list_paused(self.bot, "researches", planet):
            raise Interrupted("priorités modifiées")
        await self._click_research(label)
        # Une seule recherche à la fois : on n'en tente pas d'autre avant sa fin. Estimation d'abord (durée de la carte), puis
        # l'heure de fin donnée par le jeu quand la file s'affiche.
        self._set_busy(time.time() + (card.duration_s or 3600.0) * COOLDOWN_MARGIN + COOLDOWN_EXTRA_SECONDS)
        sentence = f"{label} niveau {(card.level or 0) + 1} sur {planet}"
        if await self._debited(before, card):
            self._unconfirmed = 0
            if pilot:
                pilot.record_debit(self.bot, sentence)
            self.bot.log(f"Recherche lancée : {sentence}.", event=True, kind="launch")
            await self._learn_end()
        else:
            self._unconfirmed += 1
            self.bot.log(f"Clic sur « Rechercher » fait ({sentence}) mais le débit des ressources n'a pas été constaté.", "warn", event=True, kind="attention")
            if self._unconfirmed >= UNCONFIRMED_LIMIT:
                optimisation_pass.suspend(self.bot, "researches")
                self.bot.log("Recherches désactivées : deux lancements de suite non confirmés. Vérifiez à l'écran avant de les réactiver.", "error", event=True, kind="attention")
                raise Interrupted("désactivées après deux lancements non confirmés")
        return sentence

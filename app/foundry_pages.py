"""Fonderie : ce que le bot lit et clique dans le jeu (Opérations).

Relevé du vrai jeu (Kael, 2026-12-08, lecture seule) :
  - `operations` › « Missions en cours » : une carte `section.grouped-operation` par attaque groupée (titre « Attaque groupée », cible
    `.grouped-operation__target` « Fonderie de <alliance> », adresse `.grouped-operation__address`, bloc `.grouped-operation__engagement`
    avec le compte à rebours (`role=timer`) et l'heure de l'engagement `<time datetime=…>`). Le bot ne clique jamais « Rappeler ma
    flotte » ni « Annuler l'opération » ;
  - `operations?method=FLEET&mission=RECYCLE` : bouton « Débris » actif d'office, champ « Cible », lignes « Recycleur I » et
    « Recycleur II » (« Stock : N », champ « Quantité … »), lancement `#raid-launch-btn` (« LANCEMENT BLOQUÉ » tant qu'il est grisé).
    Le stock affiché est celui de la planète active.
"""

from __future__ import annotations

import asyncio
import random
import time

from playwright.async_api import Error as PlaywrightError

from . import human
from .builder import ConstructionPass
from .explorer import CLEAR_MARK_JS, LAUNCH_STATE_JS, MARK_TARGET_JS, TARGET_ATTRIBUTE, TARGET_VALUE_JS, compact
from .foundry import UNITS
from .planets import GameUiError
from .ruins import parse_travel as parse_words_travel
from .transport_ships import SHIP_ROWS_JS, parse_available
from .transporter import TRAVEL_TIME_JS, parse_travel as parse_clock_travel

OPERATIONS_WAIT_SECONDS = 8.0
PAGE_WAIT_SECONDS = 10.0
QUANTITY_WAIT_SECONDS = 4.0
CONFIRM_WAIT_SECONDS = 8.0
FILL_TIMEOUT_MS = 5000
TRAVEL_WAIT_SECONDS = 3.0  # le jeu calcule le trajet un instant après la saisie de la cible
RECYCLE_PATH = "operations?method=FLEET&mission=RECYCLE"
LAUNCH_BUTTON = "#raid-launch-btn"

# Cartes « Attaque groupée » visibles dans Opérations › Missions en cours (texte seulement, jamais de bouton).
OPERATIONS_JS = r"""() => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const vis = (e) => e.getClientRects().length > 0;
  return [...document.querySelectorAll('section.grouped-operation')].filter(vis).map((s) => {
    const q = (sel) => { const e = s.querySelector(sel); return e ? text(e) : ''; };
    const time = s.querySelector('.grouped-operation__engagement time');
    return { title: q('header h3'), target: q('.grouped-operation__target'), address: q('.grouped-operation__address'),
             iso: time ? (time.getAttribute('datetime') || '') : '', clock: time ? text(time) : '',
             countdown: q('.grouped-operation__engagement [role=timer]'),
             resolving: !!s.querySelector('[data-testid="grouped-attack-resolving"]') };
  });
}"""

# Texte de « Heure d'arrivée » (ce que le jeu annonce pour la flotte composée) et message de refus de la cible.
ARRIVAL_JS = r"""() => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const leaves = [...document.querySelectorAll('main *')].filter((e) => e.children.length === 0 && e.getClientRects().length > 0 && text(e));
  const i = leaves.findIndex((e) => /^Heure d.arrivée$/i.test(text(e)));
  const refused = leaves.find((e) => /Impossible de vérifier la destination/i.test(text(e)));
  return { arrival: i >= 0 && leaves[i + 1] ? text(leaves[i + 1]) : null, refused: refused ? text(refused) : null };
}"""

# Le bouton de lancement : texte et état (« LANCEMENT BLOQUÉ » tant qu'il est grisé).
LAUNCH_JS = r"""() => {
  const b = [...document.querySelectorAll('#raid-launch-btn')].find((e) => e.getClientRects().length);
  return b ? { text: (b.textContent || '').replace(/\s+/g, ' ').trim(), disabled: !!b.disabled } : null;
}"""


class FoundryPages(ConstructionPass):
    """Accès au jeu pour la Fonderie (la logique d'envoi programmé est dans `foundry_pass.py`)."""

    feature_id = "foundry"

    def __init__(self, bot) -> None:
        super().__init__(bot)
        self._mouse_at: tuple[float, float] | None = None  # point du bouton de lancement où la souris attend (voir `arm_launch`)

    # ------------------------------------------------------------------ attaques groupées
    async def read_operations(self) -> list[dict]:
        """Cartes « Attaque groupée » de la page Opérations (liste vide si le jeu n'en affiche aucune après quelques secondes)."""
        await self._goto("operations")
        end = time.monotonic() + OPERATIONS_WAIT_SECONDS
        while time.monotonic() < end:
            cards = await self._eval(OPERATIONS_JS)
            if cards:
                await asyncio.sleep(1.0)  # les cartes arrivent avec leurs compteurs : une seconde de plus pour des chiffres complets
                return await self._eval(OPERATIONS_JS) or cards
            await asyncio.sleep(0.5)
        return []

    # ------------------------------------------------------------------ recycleurs d'une planète
    async def open_recycling(self) -> None:
        await self._goto(RECYCLE_PATH)
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end:
            if await self.page.locator('input[aria-label^="Quantité Recycleur"]').count() or await self.page.locator(LAUNCH_BUTTON).count():
                return
            await asyncio.sleep(0.25)
        raise GameUiError("la page Opérations › Flotte › Recyclage ne s'affiche pas")

    async def _on_recycling(self) -> bool:
        return "mission=RECYCLE" in self.page.url and await self.page.locator(LAUNCH_BUTTON).count() > 0

    async def read_stock(self) -> dict[str, int]:
        """Stock de Recycleur I et II de la planète active (0 si la ligne n'existe pas : le joueur n'en a jamais eu)."""
        available = parse_available(await self._eval(SHIP_ROWS_JS))
        return {unit: available.get(unit, 0) for unit in UNITS}

    async def stock_of(self, planet: str) -> dict[str, int]:
        """Se place sur la planète (page Recyclage) et attend que les chiffres affichés soient les siens avant de lire le stock."""
        if not await self._on_recycling():
            await self.open_recycling()
        await self._select_planet(planet)
        await self._settle(planet, read=self._read_signature)
        stock = await self.read_stock()
        await self._remember(planet, read=self._read_signature)
        return stock

    async def _read_signature(self) -> tuple:
        return tuple(sorted((await self.read_stock()).items()))

    # ------------------------------------------------------------------ trajet
    async def read_travel(self, wait: float = TRAVEL_WAIT_SECONDS) -> int | None:
        """« Temps de trajet » affiché pour la flotte composée, en secondes. None : illisible (« — »), ce qui arrive tant que le jeu
        refuse la cible (relevé Kael 09/12 : avant l'impact « Impossible de vérifier la destination »)."""
        end = time.monotonic() + wait
        while True:
            raw = await self.page.evaluate(TRAVEL_TIME_JS)
            seconds = parse_words_travel(raw or "") or parse_clock_travel(raw)
            if seconds or time.monotonic() >= end:
                return int(seconds) if seconds else None
            await asyncio.sleep(0.3)

    async def read_arrival(self) -> dict:
        """{arrival: heure d'arrivée annoncée par le jeu, refused: message de refus de la cible} (None si absent)."""
        return await self.page.evaluate(ARRIVAL_JS)

    # ------------------------------------------------------------------ préparation et lancement
    async def _fill_target_field(self, value: str, click: bool) -> None:
        """Remplit le champ « Cible » (repéré de nouveau à chaque fois : le jeu peut redessiner le formulaire à chaque saisie)."""
        page = self.page
        if not await page.evaluate(MARK_TARGET_JS, TARGET_ATTRIBUTE):
            raise GameUiError("champ Cible introuvable")
        try:
            field = page.locator(f"[{TARGET_ATTRIBUTE}]").first
            await self._guard()
            if click:
                await human.click(page, field, self.settings)
            await field.fill(value, timeout=FILL_TIMEOUT_MS)
        except PlaywrightError as exc:
            raise GameUiError("le champ « Cible » ne répond pas") from exc
        finally:
            await page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)

    async def fill_target(self, address: str) -> bool:
        """Tape l'adresse de la Fonderie dans « Cible » (champ vidé puis rempli : chaque saisie réveille la validation du jeu).
        Vrai si le champ contient ensuite l'adresse."""
        await self._fill_target_field("", True)
        await self._fill_target_field(compact(address), False)
        await asyncio.sleep(0.4)
        value = await self.page.evaluate(TARGET_VALUE_JS)
        return bool(value) and compact(value).upper() == compact(address).upper()

    async def set_counts(self, counts: dict[str, int]) -> dict[str, int]:
        """Saisit les quantités de chaque recycleur (les autres lignes à zéro) ; renvoie ce que les champs contiennent ensuite."""
        shown: dict[str, int] = {}
        for unit in UNITS:
            field = self.page.get_by_label(f"Quantité {unit}", exact=True)
            if not await field.count():
                if counts.get(unit):
                    raise GameUiError(f"champ « Quantité {unit} » introuvable")
                continue
            wanted = counts.get(unit, 0)
            await self._guard()
            await human.click(self.page, field.first, self.settings)
            await field.first.fill(str(wanted) if wanted else "")
            digits = "".join(ch for ch in await field.first.input_value() if ch.isdigit())
            shown[unit] = int(digits) if digits else 0
        return shown

    async def launch_state(self) -> dict | None:
        return await self.page.evaluate(LAUNCH_JS)

    async def blocked_reason(self) -> str:
        """Ce que la page dit quand le lancement est bloqué (pour le journal)."""
        state = await self.page.evaluate(LAUNCH_STATE_JS)
        refused = (await self.read_arrival())["refused"]
        return " ; ".join(([refused] if refused else []) + state["buttons"] + state["facts"]) or "rien de lisible"

    async def is_ready(self) -> bool:
        state = await self.launch_state()
        return bool(state) and not state["disabled"] and "bloqu" not in state["text"].casefold()

    async def arm_launch(self) -> None:
        """Amène la souris sur le bouton de lancement : le clic final part alors sans trajet de souris (précision à la seconde)."""
        box = await self.page.locator(LAUNCH_BUTTON).first.bounding_box()
        if box is None:
            return
        x = box["x"] + box["width"] * random.uniform(0.3, 0.7)
        y = box["y"] + box["height"] * random.uniform(0.3, 0.7)
        await self.page.mouse.move(x, y, steps=random.randint(10, 25))
        self._mouse_at = (x, y)

    async def click_launch(self) -> None:
        """Clic immédiat au point où la souris attend s'il tombe sur le bouton ; sinon clic normal."""
        point, self._mouse_at = self._mouse_at, None
        button = self.page.locator(LAUNCH_BUTTON).first
        await self._guard()
        try:
            if point is not None and await button.evaluate("(el, [x, y]) => el.contains(document.elementFromPoint(x, y))", list(point)):
                await self.page.mouse.click(point[0], point[1], delay=random.randint(40, 120))
                return
        except PlaywrightError:
            pass
        await human.click(self.page, button, self.settings)

    async def confirm_sent(self, before: dict[str, int], counts: dict[str, int]) -> bool:
        """Le départ est constaté quand le stock d'un recycleur envoyé a baissé (le jeu vide aussi les champs, mais le stock fait foi)."""
        end = time.monotonic() + CONFIRM_WAIT_SECONDS
        while time.monotonic() < end:
            now = await self.read_stock()
            if any(now[u] < before.get(u, 0) for u in counts):
                return True
            await asyncio.sleep(0.4)
        return False

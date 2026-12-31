"""Chantier spatial (page /shipyard) : scan des modèles de vaisseaux, Assemblages (construction avec des ressources) et Composants.

Relevé sur le vrai jeu (2026-11-07) :
  - onglets role=tab « Assemblages », « Réparation », « Composants », « Modèle », « Recyclage » ;
  - Assemblages : une <article> par modèle ; titre + « En service : N » + « Civil »/« Militaire » dans un même bouton ; deux boutons
    « Construction » / « Assemblages » (aria-pressed) ; en mode Construction, le coût d'UNE unité est dans trois éléments au
    aria-label « FER : … » / « CRISTAL : … » / « ÉTHER : … », puis champ « Qté » (aria-label), « MAX », durée et « Lancer » ;
  - Composants : une ligne par composant ; nom dans un <span title="nom">, « ×N », coût « F: … C: … E: … » (par unité), durée,
    champ « Qté » (placeholder), « MAX » et un bouton d'icône dont le title est « Produire ».
Le bot ne construit les vaisseaux qu'avec des RESSOURCES (mode Construction) ; il ne touche ni à Réparation, ni à Modèle, ni à Recyclage.
"""

from __future__ import annotations

import asyncio
import re
import time

from . import human
from .builder import ConstructionPass
from .component_counts import ComponentCounts, counts_from_cards
from .components import COMPONENT_LABELS
from .economy_state import Production
from .numbers import norm
from .planets import GameUiError, Interrupted
from .quantity_pass import CLEAR_MARK_JS, TARGET_ATTRIBUTE, QuantityPass
from .recruiter import TAB_SWITCH_SECONDS, parse_count

_PRELUDE_JS = """
const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
// Durée : unités en minuscules (« 21,43 s », « 10 min 5 s ») pour ne pas confondre avec « 2,33 M ».
const DURATION = /^(?:\\d+(?:[.,]\\d+)?\\s*(?:j|d|h|min|m|s)\\s*)+$/;
const COST_LETTER = { FER: 'F', CRISTAL: 'C', 'ÉTHER': 'E' };
const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\\s+/g, ' ').trim();
// Carte de modèle : un <article> avec « En service : N », même si les commandes sont absentes.
function shipCards() {
  const out = [];
  for (const art of document.querySelectorAll('article')) {
    const construction = [...art.querySelectorAll('button')].find((b) => text(b) === 'Construction');
    const svc = [...art.querySelectorAll('span')].find((s) => /^En service\\s*:/i.test(text(s)));
    if (svc && svc.parentElement.firstElementChild !== svc && shipName(svc)) out.push([art, svc, construction]);
  }
  return out;
}
const shipName = (svc) => text(svc.parentElement.firstElementChild);
// Ligne de composant : le plus grand bloc qui ne contient qu'UN champ « Qté ».
function componentRows() {
  return [...document.querySelectorAll('input[placeholder="Qté"]')].map((input) => {
    let row = input;
    while (row.parentElement && row.parentElement.querySelectorAll('input[placeholder="Qté"]').length === 1) row = row.parentElement;
    return row;
  });
}
const componentName = (row) => { const s = [...row.querySelectorAll('span[title]')].find((e) => e.getAttribute('title') === text(e)); return s ? text(s) : ''; };
"""

READ_SHIPS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const cards = shipCards().map(([art, svc, construction]) => {
    const head = svc.parentElement;
    const kind = [...head.children].filter((e) => e !== svc && e !== head.firstElementChild).map(text)[0] || '';
    const owned = (text(svc).match(/^En service\\s*:\\s*(\\d[\\d\\s\\u00a0\\u202f]*)$/i) || [])[1] || null;
    const costs = {};
    art.querySelectorAll('[aria-label]').forEach((e) => {
      const m = /^(FER|CRISTAL|ÉTHER)\\s*:\\s*(.+)$/i.exec(e.getAttribute('aria-label') || '');
      if (m) costs[COST_LETTER[m[1].toUpperCase()]] = m[2];
    });
    const dur = [...art.querySelectorAll('span')].find((s) => !s.hasAttribute('aria-label') && DURATION.test(text(s)));
    const max = [...art.querySelectorAll('button')].find((b) => text(b) === 'MAX');
    const mode = construction?.getAttribute('aria-pressed');
    const active = mode === 'true';
    const switchable = mode === 'false' && !construction.matches(':disabled, [aria-disabled="true"]');
    const input = art.querySelector('input[type=number]');
    return { name: shipName(svc), kind, owned, costs, duration: dur ? text(dur) : '',
             can: active && !!input && !!max && !max.matches(':disabled, [aria-disabled="true"]'),
             reason: !active ? "mode Construction indisponible" : !input ? "champ de quantité absent" :
                     !max ? "bouton MAX absent" : "bouton MAX grisé",
             mode: active ? 'construction' : switchable ? 'assemblages' : 'indisponible' };
  });
  return { cards };
}"""
)

MARK_SHIP_JS = (
    "(args) => {"
    + _PRELUDE_JS
    + """
  const [wanted, attribute] = args;
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const [art, svc, construction] of shipCards()) {
    if (norm(shipName(svc)) !== wanted) continue;
    if (args[2] !== 'switch' && construction?.getAttribute('aria-pressed') !== 'true') return false;
    art.setAttribute(attribute, '1');
    return true;
  }
  return false;
}"""
)

READ_COMPONENTS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const cards = componentRows().filter((row) => componentName(row)).map((row) => {
    const spans = [...row.querySelectorAll('span')];
    const costs = {};
    spans.forEach((s) => { const m = text(s).match(/^([FCE]):\\s*(.+)$/); if (m) costs[m[1]] = m[2]; });
    const own = spans.map(text).find((t) => /^×\\s*\\d[\\d\\s\\u00a0\\u202f]*$/.test(t));
    const dur = spans.find((s) => DURATION.test(text(s)));
    const go = [...row.querySelectorAll('button')].find((b) => (b.getAttribute('title') || '') === 'Produire');
    const max = [...row.querySelectorAll('button')].find((b) => text(b) === 'MAX');
    return { name: componentName(row), owned: own ? own.replace(/^×\\s*/, '') : null, costs, duration: dur ? text(dur) : '',
             reason: !go ? "bouton Produire absent" : !max ? "bouton MAX absent" : "bouton MAX grisé",
             can: !!go && !!max && !max.disabled };
  });
  return { cards };
}"""
)

MARK_COMPONENT_JS = (
    "(args) => {"
    + _PRELUDE_JS
    + """
  const [wanted, attribute] = args;
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const row of componentRows()) {
    if (norm(componentName(row)) !== wanted) continue;
    row.setAttribute(attribute, '1');
    return true;
  }
  return false;
}"""
)


class ShipPass(QuantityPass):
    """Assemblages : construit des vaisseaux (modèles déjà créés) avec des ressources, en mode « Construction »."""

    feature_id = "ships"
    title = "Assemblages"
    tab = "Assemblages"
    read_js = READ_SHIPS_JS
    mark_js = MARK_SHIP_JS
    go_name = re.compile(r"^Lancer$", re.I)

    async def _ready(self, label: str) -> None:
        """Le vaisseau doit être en mode Construction (ressources) : bascule la carte si besoin et vérifie le résultat."""
        page = self.page
        if not await page.evaluate(MARK_SHIP_JS, [norm(label), TARGET_ATTRIBUTE, "switch"]):
            return  # carte introuvable : `_line` le signale
        try:
            raw = next((c for c in (await self._eval(READ_SHIPS_JS))["cards"] if norm(c["name"]) == norm(label)), None)
            if raw is None or raw["mode"] != "assemblages":
                return
            button = page.locator(f"[{TARGET_ATTRIBUTE}]").first.get_by_role("button", name="Construction", exact=True)
            await self._guard()
            await human.click(page, button.first, self.settings)
        finally:
            await page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)
        for _ in range(20):
            raw = next((c for c in (await self._eval(READ_SHIPS_JS))["cards"] if norm(c["name"]) == norm(label)), None)
            if raw is not None and raw["mode"] == "construction":
                return
            await asyncio.sleep(0.15)
        raise GameUiError(f"impossible de passer « {label} » en mode Construction")


class ComponentPass(QuantityPass):
    """Composants : produit des composants avec des ressources (bouton « Produire »)."""

    feature_id = "components"
    title = "Composants"
    tab = "Composants"
    read_js = READ_COMPONENTS_JS
    mark_js = MARK_COMPONENT_JS
    go_name = re.compile(r"^Produire$", re.I)
    ids: dict[str, str] | None = None  # {nom normalisé: id} pour le tableau des effectifs ; None = les composants
    where = "l'onglet Composants"  # où le jeu affiche les effectifs : pour les messages
    noun = "composants"

    def __init__(self, bot, store, counts: ComponentCounts | None = None, labels: dict[str, str] | None = None) -> None:
        super().__init__(bot, store, labels or COMPONENT_LABELS)
        self.counts = counts  # effectif de chaque composant sur chaque planète, pour le tableau de l'onglet Composants
        self.reading = False  # relevé de toutes les planètes en cours

    async def _observe(self, planet: str) -> None:
        """Note l'effectif des éléments de la planète visitée (page à jour, avant la production du passage)."""
        if self.counts is None:
            return
        counts = counts_from_cards(await self._read_pop_cards(), self.ids)
        if counts:
            self.counts.set_planet(planet, counts, "passage")

    async def _direct(self, source: str) -> Production | None:
        data = await super()._direct(source)
        if data is not None and self.counts is not None:
            self.counts.set_all(data.counts, source)
        return data

    async def survey(self, source: str) -> dict:
        """Relève les stocks en une fois ou par planète. Un échec conserve les effectifs déjà connus."""
        if self.counts is None or self.reading:
            return self.counts.get() if self.counts is not None else {}
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            self.counts.set_error(reason[0].upper() + reason[1:])
            return self.counts.get()
        self.reading = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                if await self._direct(source) is None:
                    await self._survey(source)
        except (Interrupted, GameUiError) as exc:
            self.counts.set_error(f"Relevé impossible : {exc}")
        finally:
            self.reading = False
        return self.counts.get()

    async def _survey(self, source: str) -> None:
        planets = self._planets()
        if not planets:
            self.counts.set_error("Aucune planète connue : lancez un scan des planètes (Réglages › Compte et univers)")
            return
        read = 0
        failures: list[str] = []
        for planet in planets:
            try:
                await self._open_yard()
                await self._select_planet(planet)
                await self._settle(planet, self._cards_signature)
                counts = counts_from_cards(await self._read_pop_cards(), self.ids)
                if counts:
                    self.counts.set_planet(planet, counts, source)
                    read += 1
                await self._remember(planet, self._cards_signature)
            except Interrupted:
                raise
            except Exception as exc:  # GameUiError, mais aussi erreur Playwright (navigation lente, page rechargée…) : jamais fatal
                failures.append(f"{planet} : {str(exc) or type(exc).__name__}")  # on passe à la planète suivante
        if failures:
            reason = " ; ".join(failures[:3]) + (f" (et {len(failures) - 3} autre(s))" if len(failures) > 3 else "")
            self.counts.set_error(f"Relevé incomplet ({read} planète(s) sur {len(planets)}) : {reason}")
            self.bot.log(f"{self.title} : relevé incomplet ({reason}).", "warn", event=True)
        elif not read:
            self.counts.set_error(f"Aucun effectif lisible dans {self.where}")
            self.bot.log(f"{self.title} : aucun effectif lisible dans {self.where}.", "warn", event=True)
            return
        self.bot.log(f"Effectifs de {self.noun} relevés ({source}) : {read} planète(s) sur {len(planets)}.", event=source == "manuel")


class ModelScanner(ConstructionPass):
    """Lit la liste des modèles de l'onglet Assemblages (lecture seule : ni quantité saisie, ni lancement)."""

    async def list_models(self) -> list[dict]:
        page = self.page
        if page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] != "shipyard":
            await self._guard()
            root = page.url.split("/game/")[0] + "/game/" + page.url.split("/game/")[1].split("/")[0]
            await page.goto(f"{root}/shipyard", wait_until="domcontentloaded", timeout=30_000)
        tab = page.get_by_role("tab", name="Assemblages", exact=True)
        end = time.monotonic() + TAB_SWITCH_SECONDS
        while time.monotonic() < end and not await tab.count():
            await asyncio.sleep(0.25)
        if not await tab.count():
            raise GameUiError("la page « Chantier spatial » ne s'affiche pas")
        cards = (await self._eval(READ_SHIPS_JS))["cards"]
        if not cards:
            await self._guard()
            await human.click(page, tab.first, self.settings)
            for _ in range(32):
                cards = (await self._eval(READ_SHIPS_JS))["cards"]
                if cards:
                    break
                await asyncio.sleep(0.25)
        # Les effectifs affichés sont ceux de la planète active du jeu (pas du joueur entier) : on garde son nom pour que
        # le relevé ne soit pas pris pour un total (le même modèle donne 0 sur une planète et 1 583 sur une autre).
        try:
            planet = await self._current_planet()
        except GameUiError:
            planet = ""
        models = []
        for card in cards:
            owned = parse_count(card.get("owned"))
            models.append({"name": card["name"], "kind": card["kind"].lower(), "owned": owned, "planet": planet})
        return models

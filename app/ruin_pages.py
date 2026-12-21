"""Recyclage des ruines : ce que le bot lit et clique dans le jeu (Galaxie, fenêtre de mission « Recyclage », page Événements).

Tout vient d'un relevé du vrai jeu (2026-12-02) :
  - Galaxie › onglet « Secteurs » : listes « Secteur » (A–Z) et « Sous-zone » (tranches de 20) ; elles suivent les filtres de la
    carte (menu « Filtres », cases à cocher, « Mémoriser mes filtres » décoché = filtres propres à la session). Une ruine y est
    une ligne « Ruines d’événement » suivie de son adresse ;
  - recherche « Coordonnées ou pseudo » : le résultat recentre la carte, la liste « Ensemble » met la ruine en première ligne avec
    le bouton « Récupérer les débris » ; il ouvre la fenêtre de mission déjà réglée (Flotte, Recyclage, Cible, Débris) ;
  - fenêtre : « Moyen de lancement », lignes « Recycleur I » (« Stock : N », champ « Quantité … », bouton « Max »), « Temps de
    trajet », « Heure d’arrivée », bouton « LANCER LA FLOTTE » (ou « LANCEMENT BLOQUÉ »). Le bot ne touche jamais à
    « Mobilisation générale », « ACTIVER LE CHAMP DE FORCE » ni « DÉSACTIVER LES PILIERS » ;
  - « Expire dans mm:ss » et « Maximum : N recycleurs » s'affichent dans l'infobulle de la ruine (survol du repère sur la carte).
"""

from __future__ import annotations

import asyncio
import re
import time

from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from . import human
from .builder import ConstructionPass
from .planets import GameUiError
from .ruins import parse_address, parse_expire, parse_maximum, parse_rules, parse_travel
from .step_clock import StepClock, lap

PAGE_WAIT_SECONDS = 10.0
PASTE_WAIT_SECONDS = 4.0  # le résultat d'une adresse collée doit venir vite, sinon on retape l'adresse
DIALOG_WAIT_SECONDS = 8.0
LAUNCH_CONFIRM_SECONDS = 15.0
LIST_SETTLE_SECONDS = 4.0
LIST_POLL_SECONDS = 0.35
MARK = "data-bot-ruin"
FILTERS_BUTTON = re.compile(r"^Filtres\b")  # « Filtres » ou « Filtres 18 » quand des filtres sont réglés
OPENER_BUTTON = re.compile(r"^apparitions$", re.I)  # le jeu écrit ce bouton en majuscules
EVENTS_TAB = re.compile(r"^Événements$")
RULES_CARD = re.compile(r"^Événement\s*·.*Ruée de Ruines", re.I)
LAUNCH_BUTTON = re.compile(r"^LANCER LA FLOTTE$", re.I)
SEARCH_INPUT = 'input[aria-label="Recherche de destination"]'
SECTOR_SELECT = "Secteur"  # libellés des deux listes déroulantes de l'onglet « Secteurs »
SUBZONE_SELECT = "Sous-zone"
MAP_AREA = 'main[aria-label="Carte continue de la galaxie"]'
HOVER_OFFSETS = ((0, -30), (0, 0), (0, -60), (0, 30), (-30, -30), (30, -30))  # le repère est un peu au-dessus du centre

# Marque (attribut) le premier élément visible du sélecteur dont le texte contient `needle`.
MARK_BY_TEXT_JS = r"""([selector, needle, attr]) => {
  const el = [...document.querySelectorAll(selector)].find((e) => e.getClientRects().length
    && (e.textContent || '').replace(/\s+/g, ' ').includes(needle));
  if (!el) return false;
  el.setAttribute(attr, '1');
  return true;
}"""
CLEAR_MARK_JS = "(attr) => document.querySelectorAll('[' + attr + ']').forEach((e) => e.removeAttribute(attr))"

# Bouton « Récupérer les débris » de la ligne de la ruine (liste « Ensemble »).
MARK_DEBRIS_JS = r"""([address, attr]) => {
  for (const row of document.querySelectorAll('[class*="list-row"]')) {
    if (!row.getClientRects().length) continue;
    const t = (row.textContent || '').replace(/\s+/g, ' ');
    if (!/Ruines d.événement/i.test(t) || !t.includes(address)) continue;
    const b = row.querySelector('button[aria-label="Récupérer les débris"]');
    if (b) { b.setAttribute(attr, '1'); return true; }
  }
  return false;
}"""

# Bouton « Max » du bloc qui contient le champ de quantité du vaisseau demandé.
MARK_MAX_JS = r"""([unit, attr]) => {
  const input = [...document.querySelectorAll('input[aria-label^="Quantité "]')].find(
    (e) => e.getClientRects().length && e.getAttribute('aria-label') === 'Quantité ' + unit);
  let box = input;
  while (box) {
    const b = [...box.querySelectorAll('button')].find((x) => x.getClientRects().length && (x.textContent || '').trim() === 'Max');
    if (b) { b.setAttribute(attr, '1'); return true; }
    box = box.parentElement;
  }
  return false;
}"""

# Fenêtre de mission : null si elle n'est pas ouverte, sinon ce qu'elle affiche.
DIALOG_JS = r"""() => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const vis = (e) => e.getClientRects().length > 0;
  if (![...document.querySelectorAll('h2')].some((h) => vis(h) && text(h) === 'Moyen de lancement')) return null;
  const selected = (cls) => { const b = [...document.querySelectorAll('button.' + cls + '.selected')].find(vis); return b ? text(b) : ''; };
  const leaves = [...document.querySelectorAll('body *')].filter((e) => !e.children.length && vis(e)).map(text).filter(Boolean);
  const after = (label) => { const i = leaves.indexOf(label); return i >= 0 ? (leaves[i + 1] || '') : ''; };
  const rows = [...document.querySelectorAll('input[aria-label^="Quantité "]')].filter(vis).map((input) => {
    let box = input;
    while (box && !/Stock\s*:/.test(text(box))) box = box.parentElement;
    const m = box && /Stock\s*:\s*([\d\s .,]+)/.exec(text(box));
    return { name: input.getAttribute('aria-label').slice('Quantité '.length), stock: m ? Number(m[1].replace(/\D/g, '')) : null,
             value: input.value };
  });
  const go = [...document.querySelectorAll('button')].find((b) => vis(b) && /^(LANCER LA FLOTTE|LANCEMENT BLOQUÉ)/i.test(text(b)));
  return { vector: selected('operations-vector'), mission: selected('operations-mission'), target: after('Cible'),
           travel: after('Temps de trajet'), arrival: after('Heure d’arrivée'), rows,
           launch: go ? { text: text(go), disabled: !!go.disabled } : null };
}"""

# Croix « Fermer » de la fenêtre de mission (cherchée à partir de son titre « Moyen de lancement »).
MARK_CLOSE_JS = r"""(attr) => {
  let box = [...document.querySelectorAll('h2')].find((h) => h.getClientRects().length && (h.textContent || '').trim() === 'Moyen de lancement');
  while (box) {
    const b = [...box.querySelectorAll('button')].find((x) => x.getClientRects().length && x.getAttribute('aria-label') === 'Fermer');
    if (b) { b.setAttribute(attr, '1'); return true; }
    box = box.parentElement;
  }
  return false;
}"""

# Texte de l'infobulle de la ruine survolée.
RUIN_INFO_JS = r"""() => {
  const t = [...document.querySelectorAll('body *')].filter((e) => !e.children.length && e.getClientRects().length)
    .map((e) => (e.textContent || '').replace(/\s+/g, ' ').trim());
  return { expire: t.find((x) => /^Expire dans/i.test(x)) || '', maximum: t.find((x) => /^Maximum\s*:/i.test(x)) || '' };
}"""

# Lignes « Ruines d’événement » visibles et titre de la liste (« N éléments visibles »).
RUIN_ROWS_JS = r"""() => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const rows = [...document.querySelectorAll('button')].filter((b) => b.getClientRects().length && /^Ruines d.événement/i.test(text(b))).map(text);
  const head = [...document.querySelectorAll('body *')].filter((e) => !e.children.length && e.getClientRects().length)
    .map(text).find((x) => /^\d+ éléments? visibles?$/i.test(x)) || '';
  return { rows, head };
}"""

# Cases du menu « Filtres » : [nom, cochée AVANT]. `wanted` : noms à cocher (les autres sont décochées) ; sans `wanted`, lecture seule.
FILTERS_JS = r"""(wanted) => {
  const menu = [...document.querySelectorAll('section')].find((s) => s.getAttribute('aria-label') === 'Filtres' && s.getClientRects().length);
  if (!menu) return null;
  const out = [];
  for (const label of menu.querySelectorAll('label')) {
    const input = label.querySelector('input[type=checkbox]');
    const name = (label.textContent || '').replace(/\s+/g, ' ').trim();
    if (!input || /Mémoriser/i.test(name)) continue;
    const was = input.checked;
    if (wanted && was !== wanted.includes(name)) input.click();
    out.push([name, was]);
  }
  return out;
}"""

# Texte de la fenêtre « Apparitions » (ruines par vague, cadence, plafond, durée d'affichage).
RULES_JS = r"""() => {
  // Les libellés de la vraie fenêtre portent une icône (le texte n'est pas dans un élément « feuille ») : on cherche le NŒUD TEXTE
  // « Ruines par vague », on remonte jusqu'au bloc qui contient aussi « Plafond » et « Cadence », et on lit son texte affiché.
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let box = null;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if ((node.textContent || '').trim() !== 'Ruines par vague' || !node.parentElement.getClientRects().length) continue;
    box = node.parentElement;
    break;
  }
  while (box && !(/Plafond/.test(box.innerText || '') && /Cadence/.test(box.innerText || ''))) box = box.parentElement;
  return box ? box.innerText : null;
}"""


class RuinPages(ConstructionPass):
    """Accès au jeu pour le recyclage des ruines (la logique de la vague est dans `ruiner.py`)."""

    fast_clicks = False  # vrai (sondage des Errants, GRAZI-176) : clics à la souris plus rapides, voir `human.click(fast=…)`

    async def _mark_click(self, script: str, args) -> bool:
        """Marque un élément avec `script`, clique dessus comme un joueur, puis retire la marque. Faux si introuvable."""
        page = self.page
        if not await page.evaluate(script, args):
            return False
        try:
            await self._guard()
            await human.click(page, page.locator(f"[{MARK}]").first, self.settings, fast=self.fast_clicks)
        finally:
            await page.evaluate(CLEAR_MARK_JS, MARK)
        return True

    async def _ensure_galaxy(self) -> None:
        page = self.page
        if page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] != "galaxy":
            await self._goto("galaxy")
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end and not await page.locator(SEARCH_INPUT).count():
            await asyncio.sleep(0.25)
        if not await page.locator(SEARCH_INPUT).count():
            raise GameUiError("la page Galaxie ne s'affiche pas")

    # ------------------------------------------------------------------ recherche des ruines (onglet Secteurs)
    async def _click_sectors(self, *, fast: bool = False) -> None:
        """Sur petit écran, la Galaxie masque les onglets tant que la liste est fermée."""
        page = self.page
        tab = page.get_by_role("tab", name="Secteurs", exact=True).first
        if not await tab.is_visible():
            opener = page.locator('button.continuous-map__mobile-list[aria-expanded="false"]:visible').first
            if await opener.is_visible():
                await self._guard()
                await human.click(page, opener, self.settings, fast=fast)
            try:
                await tab.wait_for(state="visible", timeout=PAGE_WAIT_SECONDS * 1000)
            except PlaywrightTimeoutError as exc:
                raise GameUiError("onglet « Secteurs » introuvable") from exc
        await self._guard()
        await human.click(page, tab, self.settings, fast=fast)

    async def _open_sectors(self) -> None:
        await self._ensure_galaxy()
        await self._click_sectors()
        if not await self._select(SECTOR_SELECT).count():
            await asyncio.sleep(1.0)
        if not await self._select(SECTOR_SELECT).count():
            raise GameUiError("listes « Secteur » et « Sous-zone » introuvables")

    async def _filters(self, wanted: list[str] | None) -> list | None:
        """Menu « Filtres » : ouvert, cases réglées sur `wanted` (ou simplement lues), puis refermé. Renvoie [nom, cochée avant]
        pour chaque case ; None : menu introuvable."""
        page = self.page
        button = page.get_by_role("button", name=FILTERS_BUTTON)
        if not await button.count():
            return None
        await human.click(page, button.first, self.settings)
        try:
            end = time.monotonic() + PAGE_WAIT_SECONDS / 2
            while True:
                result = await page.evaluate(FILTERS_JS, wanted)
                if result is not None or time.monotonic() > end:
                    return result
                await asyncio.sleep(0.1)
        finally:
            close = page.get_by_role("button", name="Fermer les filtres", exact=True)
            if await close.count():
                await human.click(page, close.first, self.settings)

    def _select(self, label: str):
        """Liste déroulante portant ce libellé (aria-label ou <label>)."""
        return self.page.locator("select").and_(self.page.get_by_label(label, exact=True))

    async def _options(self, label: str) -> list[str]:
        return await self._select(label).first.evaluate("(s) => [...s.options].map((o) => o.value)")

    async def _choose(self, label: str, value: str) -> None:
        await self._select(label).first.select_option(value=value)

    async def _list_state(self) -> tuple:
        raw = await self.page.evaluate(RUIN_ROWS_JS)
        return raw["head"], tuple(raw["rows"])

    async def _list_settled(self) -> tuple:
        """Attend que le titre et les lignes de la liste ne bougent plus (deux lectures identiques)."""
        end = time.monotonic() + LIST_SETTLE_SECONDS
        last = await self._list_state()
        while time.monotonic() < end:
            await asyncio.sleep(LIST_POLL_SECONDS)
            now = await self._list_state()
            if now == last:
                return now
            last = now
        return last

    async def scan_ruins(self, expected: int | None) -> list[str]:
        """Adresses de toutes les ruines d'événement : chaque secteur et sous-zone de l'onglet « Secteurs », avec le seul filtre
        « Ruines ». S'arrête dès que `expected` ruines sont trouvées. Les filtres du joueur sont remis ensuite."""
        await self._open_sectors()
        before = await self._filters(["Ruines"])
        if before is None:
            raise GameUiError("menu « Filtres » introuvable")
        previous = [name for name, checked in before if checked]  # filtres du joueur, remis à la fin
        found: dict[str, None] = {}
        try:
            await self._scan_all(found, expected)
        finally:
            await self._restore_filters(previous)
        return list(found)

    async def _scan_all(self, found: dict, expected: int | None) -> None:
        for sector in await self._options(SECTOR_SELECT):
            await self._choose(SECTOR_SELECT, sector)
            for zone in await self._options(SUBZONE_SELECT):
                await self._choose(SUBZONE_SELECT, zone)
                _head, rows = await self._list_settled()
                for row in rows:
                    if address := parse_address(row):
                        found.setdefault(address)
                if expected and len(found) >= expected:
                    return
                await self._guard()

    async def _restore_filters(self, checked_before: list[str]) -> None:
        """Remet les filtres comme ils étaient avant la recherche (par défaut : toutes les cases cochées)."""
        try:
            await self._filters(checked_before)
        except Exception:  # noqa: BLE001 - un filtre resté réglé sur « Ruines » n'est pas grave (propre à la session)
            pass

    # ------------------------------------------------------------------ une ruine : recherche, infobulle, fenêtre de mission
    async def search_ruin(self, address: str, submit: bool = True, clock: StepClock | None = None, fast: bool = False) -> None:
        """Tape l'adresse dans « Coordonnées ou pseudo » et choisit le résultat : la carte se recentre sur la ruine.

        `submit=False` : pas de touche Entrée. Vu sur le vrai jeu (2026-12-03, Asterion) : Entrée choisit tout de suite le premier
        résultat quand la liste est déjà affichée ; la liste disparaît alors et le bot ne retrouvait plus le bouton à cliquer.

        `clock` : chronomètre facultatif (GRAZI-176), une étape notée à chaque temps fort de la recherche.
        `fast` (GRAZI-176) : adresse collée d'un coup (la frappe touche par touche prenait ~3,6 s sur Asterion) et pas de pause après
        le clic sur le résultat ; si le jeu ne réagit pas au collage, l'adresse est retapée touche par touche."""
        page = self.page
        await self._ensure_galaxy()
        field = page.locator(SEARCH_INPUT).first
        await self._guard()
        lap(clock, "page galaxie")
        await human.click(page, field, self.settings, fast=self.fast_clicks)
        lap(clock, "clic champ")
        await page.keyboard.press("Control+a")
        settle = 0.0 if fast else 1.0
        if fast:
            await human.paste_text(page, address)
            lap(clock, "collage adresse")
            if await self._click_result(address, PASTE_WAIT_SECONDS, clock, settle):
                return
            lap(clock, "collage sans effet")
            await page.keyboard.press("Control+a")
        await human.type_text(page, address, self.settings)
        lap(clock, "frappe adresse")
        if submit:
            await page.keyboard.press("Enter")
        if not await self._click_result(address, PAGE_WAIT_SECONDS / 2, clock, settle):
            raise GameUiError(f"l'adresse {address} ne donne aucun résultat sur la carte")

    async def _click_result(self, address: str, seconds: float, clock: StepClock | None, settle: float) -> bool:
        """Clique le résultat de recherche de l'adresse dès qu'il apparaît (au plus `seconds`) ; faux s'il n'est pas venu."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if await self._mark_click(MARK_BY_TEXT_JS, ['ul[aria-label="Résultats de recherche"] button', address, MARK]):
                lap(clock, "résultat cliqué")
                if settle:
                    await asyncio.sleep(settle)
                    lap(clock, "pause après résultat")
                return True
            await asyncio.sleep(0.25)
        return False

    async def read_ruin_info(self) -> dict:
        """« Expire dans … » et « Maximum : N recycleurs » : survol du repère de la ruine, au centre de la carte recentrée."""
        page = self.page
        box = await page.locator(MAP_AREA).first.bounding_box()
        if box is None:
            return {"expire_s": None, "maximum": None}
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        for dx, dy in HOVER_OFFSETS:
            await page.mouse.move(cx + dx, cy + dy, steps=6)
            await asyncio.sleep(0.4)
            info = await page.evaluate(RUIN_INFO_JS)
            if info["expire"] or info["maximum"]:
                return {"expire_s": parse_expire(info["expire"]), "maximum": parse_maximum(info["maximum"])}
        return {"expire_s": None, "maximum": None}

    async def open_debris_dialog(self, address: str) -> dict:
        """La carte est recentrée sur la ruine (`_search`) : « Récupérer les débris » ouvre sa fenêtre de mission. Renvoie ce
        que la fenêtre affiche. Un clic perdu (le jeu redessine la liste) est refait une fois."""
        for _ in range(2):
            if not await self._mark_click(MARK_DEBRIS_JS, [address, MARK]):
                raise GameUiError(f"la ruine {address} n'apparaît pas dans la liste de la carte")
            dialog = await self._wait_dialog()
            if dialog is not None:
                return await self._check_recycling(dialog)
        raise GameUiError("la fenêtre de mission ne s'ouvre pas")

    async def _wait_dialog(self) -> dict | None:
        end = time.monotonic() + DIALOG_WAIT_SECONDS
        while time.monotonic() < end:
            dialog = await self.page.evaluate(DIALOG_JS)
            if dialog is not None:
                await asyncio.sleep(0.5)  # les chiffres s'affichent un instant après la fenêtre
                return await self.page.evaluate(DIALOG_JS)
            await asyncio.sleep(0.25)
        return None

    async def _check_recycling(self, dialog: dict) -> dict:
        """La fenêtre doit être réglée sur « Flotte » et « Recyclage » (c'est ainsi que le jeu l'ouvre) ; sinon on ne clique rien."""
        if dialog["vector"] != "Flotte" or dialog["mission"] != "Recyclage":
            raise GameUiError(f"fenêtre de mission inattendue ({dialog['vector'] or '?'} / {dialog['mission'] or '?'}), rien n'est lancé")
        return dialog

    async def read_dialog(self) -> dict | None:
        return await self.page.evaluate(DIALOG_JS)

    async def close_dialog(self) -> None:
        """Ferme la fenêtre de mission par sa croix « Fermer » (jamais un autre bouton de la fenêtre)."""
        page = self.page
        for _ in range(3):
            if await page.evaluate(DIALOG_JS) is None:
                return
            if not await self._mark_click(MARK_CLOSE_JS, MARK):
                await page.keyboard.press("Escape")
            await asyncio.sleep(0.6)
        raise GameUiError("la fenêtre de mission ne se ferme pas")

    # ------------------------------------------------------------------ quantité et lancement
    async def set_quantity(self, unit: str, quantity: int | None) -> int | None:
        """Règle le champ « Quantité <vaisseau> » : un nombre, ou (None) le bouton « Max » du jeu. Renvoie la valeur lue ensuite."""
        page = self.page
        if quantity is None:
            if not await self._mark_click(MARK_MAX_JS, [unit, MARK]):
                raise GameUiError("bouton « Max » introuvable")
        else:
            field = page.locator(f'input[aria-label="Quantité {unit}"]').first
            await self._guard()
            await human.click(page, field, self.settings)
            await page.keyboard.press("Control+a")
            await human.type_text(page, str(quantity), self.settings)
        await asyncio.sleep(0.8)
        return self.quantity_of(await self.read_dialog(), unit)

    @staticmethod
    def quantity_of(dialog: dict | None, unit: str) -> int | None:
        row = next((r for r in (dialog or {}).get("rows", []) if r["name"] == unit), None)
        digits = "".join(ch for ch in str((row or {}).get("value", "")) if ch.isdigit())
        return int(digits) if digits else None

    @staticmethod
    def stock_of(dialog: dict | None, unit: str) -> int:
        row = next((r for r in (dialog or {}).get("rows", []) if r["name"] == unit), None)
        return int((row or {}).get("stock") or 0)

    @staticmethod
    def travel_of(dialog: dict | None) -> int | None:
        return parse_travel((dialog or {}).get("travel", ""))

    async def launch_fleet(self) -> str:
        """Clique sur « LANCER LA FLOTTE » ; « launched » quand la fenêtre se ferme, sinon la raison."""
        page = self.page
        dialog = await self.read_dialog()
        go = (dialog or {}).get("launch")
        if not go or go["disabled"] or not go["text"].upper().startswith("LANCER"):
            return "lancement bloqué par le jeu (places de mission, énergie ou stock ?)"
        button = page.get_by_role("button", name=LAUNCH_BUTTON)
        await self._guard()
        await human.think(self.settings)
        await human.click(page, button.first, self.settings)
        end = time.monotonic() + LAUNCH_CONFIRM_SECONDS
        while time.monotonic() < end:
            if await page.evaluate(DIALOG_JS) is None:
                return "launched"
            await asyncio.sleep(0.3)
        return "lancement non confirmé (la fenêtre est restée ouverte)"

    # ------------------------------------------------------------------ règles de l'événement
    async def read_event_rules(self) -> dict:
        """Missions › Événements › Ruée de Ruines › « Apparitions » : ruines par vague, cadence, plafond, durée d'affichage."""
        page = self.page
        await self._goto("missions")
        opener = page.locator("button").filter(has_text=OPENER_BUTTON)
        if not await opener.count():  # carte repliée : on l'ouvre (onglet Événements, carte « Ruée de Ruines »)
            tab = page.locator("button").filter(has_text=EVENTS_TAB)
            await self._wait_count(tab, "onglet « Événements »")
            await human.click(page, tab.first, self.settings)
            card = page.locator("button").filter(has_text=RULES_CARD)
            await self._wait_count(card, "carte « Ruée de Ruines »")
            await human.click(page, card.last, self.settings)
        await self._wait_count(opener, "bouton « Apparitions »")
        await human.click(page, opener.first, self.settings)
        text = await self._wait_rules_text()
        await page.keyboard.press("Escape")
        rules = parse_rules(text or "")
        if not rules:
            raise GameUiError("règles de l'événement illisibles")
        return rules

    async def _wait_rules_text(self) -> str | None:
        """Texte de la fenêtre « Apparitions » dès qu'elle est affichée (elle s'ouvre avec un léger délai)."""
        end = time.monotonic() + PAGE_WAIT_SECONDS / 2
        while time.monotonic() < end:
            text = await self.page.evaluate(RULES_JS)
            if text:
                return text
            await asyncio.sleep(0.25)
        return None

    async def _wait_count(self, locator, label: str) -> None:
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end:
            if await locator.count():
                return
            await asyncio.sleep(0.25)
        raise GameUiError(f"{label} introuvable")

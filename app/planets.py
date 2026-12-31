"""Lecture des planètes dans le menu du joueur, déjà présent sur certaines pages même quand il est fermé."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Awaitable, Callable

from . import human, interruptions
from .numbers import norm, parse_amount

# Le bouton du jeu s'appelait « Planètes », il s'appelle « Planètes / Favoris / Piliers » (devlog 1.1.25) : on accepte
# les deux. Le sous-onglet « Planètes » de la fenêtre ouverte est caché tant qu'elle est fermée, il n'est pas pris.
# Pas de « / » dans le motif : Playwright l'envoie au navigateur sous forme de littéral /…/ et un « / » non échappé
# le rend invalide.
PLANETS_LAUNCHER_RE = re.compile(r"^Planètes(\s.*)?$")

# Les libellés accessibles du menu sont disponibles dans la page, comme pour les capacités des hangars.
READ_PLANETS_JS = r"""
(menuOnly) => {
  const text = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
  const COORD = /^[A-Z]\d{2} \d{2} \d{2}$/;
  const leavesOf = (root) => [...root.querySelectorAll('*')].filter((el) => el.children.length === 0 && text(el) !== '');
  const isCoord = (el) => COORD.test(text(el));
  const out = [], seen = new Set();
  // Les destinations de fouille et les champs Cible de la page ont eux aussi des coordonnées.
  const shown = el => el.getClientRects().length > 0;
  const menu = document.querySelector('[data-testid="planet-utility-scroll"]');
  if (menu) {
    let row;
    for (const el of menu.querySelectorAll('[aria-label]')) {
      const label = el.getAttribute('aria-label').replace(/\s+/g, ' ').trim();
      const entry = /^(.*\S)\s+([A-Z]\d{2} \d{2} \d{2})$/.exec(label);
      if (el.tagName === 'BUTTON' && entry) {
        row = {name: entry[1], coords: entry[2], stocks: [null, null, null]};
        out.push(row);
      }
      const stock = /^(FER|CRISTAL|ÉTHER)\s*:\s*(.+)$/i.exec(label);
      if (row && stock) row.stocks[['FER','CRISTAL','ÉTHER'].indexOf(stock[1].toUpperCase())] = stock[2];
    }
    if (out.length && (!menuOnly || out.every(p => p.stocks.every(Boolean)))) return out;
  }
  if (menuOnly) return [];
  // Variante sans libellé ARIA : rester dans la fenêtre ouverte, même si les lignes sont des div.
  let root = menu && shown(menu) ? menu : null;
  for (const b of document.querySelectorAll('button')) {
    if (root || !shown(b) || b.closest('main') || (b.getAttribute('aria-label') || text(b)) !== 'Fermer') continue;
    for (let box = b.parentElement; box && box !== document.body; box = box.parentElement) {
      if (box.querySelector('main')) break;
      if (leavesOf(box).some(isCoord)) { root = box; break; }
    }
  }
  if (!root) return [];
  for (const coord of leavesOf(root).filter(isCoord).filter(shown)) {
    // L'entrée d'une planète = le plus grand ancêtre (6 niveaux au plus) qui ne contient que ces coordonnées-là :
    // bouton, lien ou ligne, la balise n'a pas d'importance.
    let best = null;
    for (let node = coord.parentElement, depth = 0; node && node !== root && depth < 6; node = node.parentElement, depth++) {
      const leaves = leavesOf(node);
      if (leaves.filter(isCoord).length !== 1 || leaves.length > 12) break;
      best = leaves;
    }
    const ci = best ? best.indexOf(coord) : -1;
    if (ci < 1 || best.length < 5) continue;
    const entry = { name: text(best[ci - 1]), coords: text(coord), stocks: best.slice(ci + 1, ci + 4).map(text) };
    const key = entry.name + '|' + entry.coords;
    if (!seen.has(key)) { seen.add(key); out.push(entry); }
  }
  return out;
}
"""


# Diagnostic quand la liste ne s'affiche pas : que des comptes et des libellés d'onglets (jamais de noms, de coordonnées
# ni de stocks), pour comprendre ce que la page contient sans exposer les données du joueur.
DIAGNOSE_JS = """
() => {
  const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
  const COORD = /^[A-Z]\\d{2} \\d{2} \\d{2}$/;
  const leaves = (root) => [...root.querySelectorAll('*')].filter((el) => el.children.length === 0 && text(el) !== '');
  const buttons = [...document.querySelectorAll('button')];
  const coordLeaves = leaves(document).filter((el) => COORD.test(text(el)));
  return {
    buttons: buttons.length,
    coordLeaves: coordLeaves.length,
    coordInButtons: buttons.filter((b) => leaves(b).some((el) => COORD.test(text(el)))).length,
    tabs: buttons.map(text).filter((t) => /^(Planètes|Favoris|Piliers)$/.test(t)),
    dialogs: document.querySelectorAll('[role=dialog]').length,
  };
}
"""


def describe_diagnostic(info: dict | None) -> str:
    """Phrase courte pour le journal et le message d'erreur du scan."""
    if not info:
        return "page illisible"
    tabs = ", ".join(info.get("tabs") or []) or "aucun"
    return (f"{info.get('buttons', '?')} boutons, {info.get('coordLeaves', '?')} coordonnées vues dont "
            f"{info.get('coordInButtons', '?')} dans un bouton, onglets : {tabs}, fenêtres : {info.get('dialogs', '?')}")


class GameUiError(Exception):
    """L'écran du jeu n'est pas celui qu'on attendait."""


class Interrupted(Exception):
    """La lecture s'arrête proprement (contrôle manuel, session fermée…)."""


@dataclass(frozen=True)
class PlanetInfo:
    name: str
    coords: str
    stocks: tuple[float | None, float | None, float | None]  # Fer, Cristal, Éther
    stock_source: str = "menu"


def _amount(raw: str | None) -> float | None:
    try:
        return parse_amount(raw) if raw else None
    except ValueError:
        return None


def parse_planets(raw: list[dict]) -> list[PlanetInfo]:
    if len({norm(p["name"]) for p in raw}) != len(raw) or len({p["coords"] for p in raw}) != len(raw):
        raise GameUiError("plusieurs planètes portent le même nom ou les mêmes coordonnées")
    return [
        PlanetInfo(p["name"], p["coords"], tuple(_amount(s) for s in (p["stocks"] + [None, None, None])[:3]))  # type: ignore[arg-type]
        for p in raw
    ]


class PlanetsReader:
    def __init__(self, bot, guard: Callable[[], Awaitable[None]]) -> None:
        self.bot = bot
        self.guard = guard  # point de contrôle appelé avant chaque action : lève Interrupted si on doit s'arrêter

    @property
    def page(self):
        page = self.bot._page
        if page is None or page.is_closed():
            raise GameUiError("le navigateur n'est pas disponible")
        return page

    @property
    def settings(self):
        return self.bot._settings

    async def _eval(self, script: str, menu_only: bool = False):
        """`page.evaluate` précédé de la fermeture d'une éventuelle fenêtre du jeu (ex. « Journal de développement »)."""
        page = self.page
        await interruptions.dismiss(page)
        return await page.evaluate(script, menu_only)

    async def _open_window(self) -> list[PlanetInfo]:
        launcher = self.page.get_by_role("button", name=PLANETS_LAUNCHER_RE).first
        if not await launcher.count():
            raise GameUiError("bouton « Planètes » introuvable")
        await self.guard()
        await human.click(self.page, launcher, self.settings)
        for _ in range(24):
            planets = parse_planets(await self._eval(READ_PLANETS_JS))
            if planets:
                return planets
            await asyncio.sleep(0.25)
        raise GameUiError(f"la liste des planètes ne s'affiche pas ({await self._diagnose()})")

    async def _diagnose(self) -> str:
        try:
            return describe_diagnostic(await self.page.evaluate(DIAGNOSE_JS))
        except Exception:  # noqa: BLE001 - le diagnostic ne doit jamais masquer l'erreur d'origine
            return "diagnostic indisponible"

    async def _close_window(self) -> None:
        close = self.page.get_by_role("button", name="Fermer", exact=True).first
        try:
            if await close.count() and await close.is_visible():
                await human.click(self.page, close, self.settings)
            else:
                await self.page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001 - la fenêtre s'est déjà fermée
            pass
        await asyncio.sleep(0.2)

    async def list_planets(self) -> list[PlanetInfo]:
        await self.guard()
        if planets := parse_planets(await self._eval(READ_PLANETS_JS, menu_only=True)):
            return planets
        planets = await self._open_window()
        await human.think(self.settings)
        await self._close_window()
        return planets

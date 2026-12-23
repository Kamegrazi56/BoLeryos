"""Recherche de forages autour des départs, puis dans les fenêtres voisines."""

from __future__ import annotations

import asyncio
from math import isqrt
from typing import TYPE_CHECKING

from .explorer import ZOOM_STEPS

if TYPE_CHECKING:
    from .miner import MiningPass

ZONE_LIMIT = 4


def offset(index: int) -> tuple[int, int]:
    """Parcours en spirale, en commençant à l'est. Chaque pas rejoint une case adjacente."""
    ring = (isqrt(index + 1) + 1) // 2
    side, step = divmod(index + 1 - (2 * ring - 1) ** 2, 2 * ring)
    return ((ring, 1 - ring + step), (ring - 1 - step, ring),
            (-ring, ring - 1 - step), (1 - ring + step, -ring))[side]


def center(view: dict) -> tuple[float, float] | None:
    bounds = view.get("boundsMilli")
    if not isinstance(bounds, list) or len(bounds) != 2:
        return None
    if not all(isinstance(p, list) and len(p) == 2 and all(isinstance(n, (int, float)) for n in p) for p in bounds):
        return None
    a, b = bounds
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


def reached(origin: dict, view: dict, x: int, y: int) -> bool:
    """Écarte les réponses intermédiaires et les mouvements bloqués au bord de la carte."""
    start, end = center(origin), center(view)
    if start is None or end is None or view.get("mode") != "DETAIL":
        return False
    a, b = origin["boundsMilli"]
    # Tolérance inférieure à une demi-case pour ne pas valider deux fois la même zone.
    for axis, steps in enumerate((x, y)):
        width = abs(a[axis] - b[axis])
        if not width or abs((end[axis] - start[axis]) / width - steps * 0.8) > 0.3:
            return False
    return True


class MiningSearch:
    def __init__(self, miner: MiningPass, settings: dict, busy: set[str], preferred: list[str]) -> None:
        self.miner = miner
        self.settings = settings
        self.busy = busy
        self.preferred = preferred
        self.exhausted: set[str] = set()
        self.remaining = ZONE_LIMIT

    async def find(self, planets: list[str]) -> tuple[str, dict] | None:
        for planet in planets:
            if planet in self.exhausted:
                continue
            site = await self.miner._find_site(planet, self.settings, self.busy, self.preferred)
            if site:
                return planet, site
            self.exhausted.add(planet)
        if not self.remaining:
            return None
        # Les départs tournent par groupes de quatre zones, même après un redémarrage.
        starts = self.settings["planets"]
        turn = self.miner.store.zone // ZONE_LIMIT % len(starts)
        planet = next(p for p in starts[turn:] + starts[:turn] if p in planets)
        async with self.miner._map_responses(planet) as (windows, pages):
            site = await self._neighbors(planet, windows, pages)
            return (planet, site) if site else None

    async def _detail(self, windows: list) -> dict:
        """Retrouve le dernier cran détaillé, même si le changement de départ a modifié le zoom."""
        action = "Recentrer la carte"
        for _ in range(ZOOM_STEPS + 3):
            before = len(windows)
            await self.miner._click_named(action)
            view = await self.miner._next_window(windows, before) or {}
            if view.get("mode") == "DETAIL":
                if action == "Zoomer":
                    return view
                action = "Dézoomer"
            elif not view and action == "Zoomer":
                break
            else:
                # Déjà centrée en vue d’ensemble, la carte peut ne rien renvoyer.
                action = "Zoomer"
        return {}

    async def _move(self, dx: int, dy: int, windows: list) -> dict:
        # Le jeu décale la caméra de 16 % par flèche. Cinq frappes laissent 20 % de recouvrement.
        surface = self.miner.page.locator("main.continuous-map").first
        if not await surface.count():
            return {}
        before = len(windows)
        for delta, positive, negative in ((dx, "Right", "Left"), (dy, "Up", "Down")):
            for _ in range(abs(delta)):
                await self.miner._guard()
                for _ in range(5):
                    await surface.press("Arrow" + (positive if delta > 0 else negative), timeout=2000)
                    await asyncio.sleep(0.06)
        await asyncio.sleep(0.35)
        return await self.miner._next_window(windows, before) or {}

    async def _neighbors(self, planet: str, windows: list, pages: list) -> dict | None:
        miner = self.miner
        origin = await self._detail(windows)
        has_origin = center(origin) is not None
        x = y = 0
        while self.remaining and has_origin:
            cursor = miner.store.zone
            index = cursor // (ZONE_LIMIT * len(self.settings["planets"])) * ZONE_LIMIT + cursor % ZONE_LIMIT
            nx, ny = offset(index)
            view = await self._move(nx - x, ny - y, windows)
            if not reached(origin, view, nx, ny):
                break
            x, y = nx, ny
            objects = view.get("objects")
            if not isinstance(objects, list):
                break
            miner.map_view = miner._view_of(view, objects, 1)
            if (view.get("pagination") or {}).get("nextAfterRef"):
                objects = objects + await miner._more_objects(view, pages)
            partial = miner.map_view["truncated"]
            label = f"Forages depuis {planet} · zone {index + 1} ({x:+d}, {y:+d})"
            miner.bot.log(label + (" · lecture incomplète." if partial else " examinée."), event=True)
            site = miner.choose_site(objects, planet, origin["boundsMilli"], self.settings, self.busy, self.preferred)
            self.remaining -= 1
            if partial and not site:
                return None
            miner.store.advance_zone(self.settings)
            if site:
                return site
            if miner.store.zone % ZONE_LIMIT == 0:
                return None
        if self.remaining:
            miner.bot.log(f"Forages depuis {planet} · lecture incomplète de la carte, zone à reprendre.", "warn", event=True)
        return None

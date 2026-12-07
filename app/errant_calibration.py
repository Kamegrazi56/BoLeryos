"""Calibrage des secteurs pour le scan des Errants : le bot cherche une adresse de chaque secteur dans la Galaxie et lit, sur les
réponses du jeu (`/map/continuous/window`), la position réelle des objets de la fenêtre (comme un joueur qui regarde la carte).

Voir errant_geo.py pour le calcul. Un calibrage raté n'invalide pas le scan : les planètes d'Errants restent classées par points,
et seul le regroupement par planète est indisponible.
"""

from __future__ import annotations

import asyncio

from .errant_geo import Geometry, fit, samples_from_objects, units
from .errants import describe_error
from .planets import GameUiError, Interrupted
from .ruin_pages import RuinPages

WINDOW_PATH = "/map/continuous/window"
SETTLE_SECONDS = 1.5  # le jeu répond à la recherche en moins d'une seconde ; on laisse arriver la dernière fenêtre
MAX_PROBE_FAILURES = 3  # recherches sans mesure de suite avant d'abandonner le calibrage


def anchors(errants: dict[str, dict], mine: list[dict]) -> dict[str, str]:
    """Une adresse par secteur à calibrer : celle d'une planète du joueur si possible (pour que ses secteurs soient sûrs), sinon
    la première d'un Errant."""
    out: dict[str, str] = {}
    candidates = [p["coords"] for p in mine] + [pl["address"] for e in errants.values() for pl in e["planets"]]
    for address in candidates:
        u = units(address)
        if u is not None:
            out.setdefault(u[0], address)
    return out


class Calibration(RuinPages):
    """Lecture des positions réelles de la carte pour placer chaque secteur."""

    async def _probe(self, address: str) -> list[tuple[str, float, float]]:
        """Cherche l'adresse (la carte se recentre dessus) et renvoie les couples (adresse, x, y) des fenêtres reçues."""
        windows: list[asyncio.Future] = []

        def on_response(response) -> None:
            if WINDOW_PATH in response.url:
                windows.append(asyncio.ensure_future(response.json()))

        self.page.on("response", on_response)
        try:
            await self.search_ruin(address, submit=False)  # sans Entrée : voir search_ruin
            await asyncio.sleep(SETTLE_SECONDS)
        finally:
            self.page.remove_listener("response", on_response)
        projections = []
        for future in windows:
            try:
                data = await future
            except Exception:  # noqa: BLE001 — réponse illisible : on regarde les autres
                continue
            projection = data.get("projection") if isinstance(data, dict) else None
            if isinstance(projection, dict) and (projection.get("mode") == "DETAIL" or projection.get("objects")):
                projections.append(projection)
        if not projections:
            return []
        objects = [o for p in projections for o in (p.get("objects") or [])]
        return samples_from_objects(objects, (address, projections[-1].get("boundsMilli")))

    async def _probe_safe(self, address: str) -> list[tuple[str, float, float]]:
        try:
            return await self._probe(address)
        except (Interrupted, asyncio.CancelledError):
            raise
        except GameUiError as exc:
            self.bot.log(f"Scan des Errants : calibrage, {exc}.", "warn", event=True)
        except Exception as exc:  # noqa: BLE001 — une recherche ratée ne doit pas arrêter le scan
            self.bot.log(f"Scan des Errants : calibrage, erreur imprévue — {describe_error(exc)}.", "warn", event=True)
        return []

    async def _calibrate(self, errants: dict[str, dict]) -> None:
        """Mesure la place de chaque secteur utile (planètes du joueur et d'Errants) et garde le calibrage si les mesures concordent."""
        mine = [p for p in self.bot.supervisor.scanned_planets if units(p.get("coords"))]
        wanted = anchors(errants, mine)
        if not wanted:
            return
        self._status["message"] = "calibrage de la place des secteurs"
        samples: list[tuple[str, float, float]] = []
        seen: set[str] = set()
        failures = 0
        for letter, address in wanted.items():
            if letter in seen:  # une fenêtre voisine a déjà mesuré ce secteur
                continue
            await self._guard()
            got = await self._probe_safe(address)
            failures = 0 if got else failures + 1
            samples += got
            seen |= {units(a)[0] for a, _, _ in got}  # type: ignore[index]
            if failures >= MAX_PROBE_FAILURES:
                break
        self._keep(fit(samples, known=self.store.geometry()), len(wanted))

    def _keep(self, geometry: Geometry | None, wanted: int) -> None:
        if geometry is None:
            self.bot.log("Scan des Errants : calibrage des secteurs impossible, le regroupement par planète reste indisponible.",
                         "warn", event=True)
            return
        self.store.save_geometry(geometry)
        self.bot.log(f"Scan des Errants : calibrage de {len(geometry.origins)} secteur(s) sur {wanted} voulu(s), "
                     f"écart moyen {geometry.residual} unités.", event=True)

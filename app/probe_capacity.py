"""Garde-fou du sondage des Errants (GRAZI-211) : ne pas lancer plus de Drones ou de Sondes que la planète de départ n'en a, ni plus de
Sondes que de places de mission libres.

Cause trouvée sur Kael le 08/12/2026 : plus aucun Drone en stock, le jeu ignorait alors les clics sans rien dire et le bot enchaînait
les erreurs. Le stock se lit sur Opérations › Piliers (lignes « Quantité Drone Terrestre » / « Quantité Sonde Spatiale », texte
« Stock : N », même lecture que le transport par les Piliers, vrai jeu 05/12) ; « Missions actives X / Y » est au même endroit.

Un stock illisible ne bloque jamais la séance : elle se déroule comme avant, sans limite, et le journal le dit.
"""

from __future__ import annotations

import asyncio
import time

from .planets import GameUiError
from .slots import MISSIONS_COUNT_JS
from .transport_ships import SHIP_ROWS_JS, parse_available

UNITS = {"pilier": "Drone Terrestre", "sonde": "Sonde Spatiale"}
LABELS = {"pilier": "Drone", "sonde": "Sonde"}
STOCK_PAGE = "operations?method=PILLARS&mission=TRANSPORT"
PAGE_WAIT_SECONDS = 10.0
ROOM_WAIT_SECONDS = 600.0  # attente maximale d'une place de mission libre (les Sondes reviennent de leur trajet)
ROOM_POLL_SECONDS = 30


def usable(stock: int | None, used: int, count: int) -> int:
    """Lancements encore permis : le nombre demandé, borné par ce qui reste en stock (stock inconnu : pas de borne)."""
    remaining = count - used
    return remaining if stock is None else max(0, min(remaining, stock - used))


def room_for_batch(room: int | None, batch_size: int) -> int:
    """Sondes à lancer avant d'aller lire leurs rapports : un lot, borné par les places de mission libres (inconnues : un lot)."""
    return batch_size if room is None else max(0, min(batch_size, room))


class ProbeCapacity:
    """Lecture du stock et des places libres. Suppose `self.page`, `self.bot`, `self._goto`, `self._select_planet` et `self._settle`
    (voir `builder.ConstructionPass`)."""

    async def _read_capacity(self, planet: str, method: str) -> dict:
        """{"stock": effectif de l'unité (None : illisible), "room": places de mission libres (None : illisible)}.
        Quitte la Galaxie : l'appelant y revient ensuite (`_open_start`)."""
        await self._goto(STOCK_PAGE)
        await self._wait_unit_rows()
        await self._select_planet(planet)  # le changement de page peut remettre la planète du compte : on choisit celle du départ
        await self._settle(planet)
        stock = parse_available(await self.page.evaluate(SHIP_ROWS_JS)).get(UNITS[method])
        counter = await self.page.evaluate(MISSIONS_COUNT_JS)
        room = None
        if counter:
            reserve = self.bot.slots.get()["reserve"]  # places que le joueur veut garder libres
            room = max(0, counter[1] - counter[0] - reserve)
        return {"stock": stock, "room": room}

    async def _wait_unit_rows(self) -> None:
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end:
            if await self.page.evaluate(SHIP_ROWS_JS):
                return
            await asyncio.sleep(0.25)
        raise GameUiError("la page Opérations › Piliers ne s'affiche pas")

    async def _wait_for_room(self, planet: str, method: str) -> dict:
        """Relit le stock et les places jusqu'à ce qu'une place se libère (au plus ROOM_WAIT_SECONDS) ; sinon GameUiError."""
        end = time.monotonic() + ROOM_WAIT_SECONDS
        while True:
            seen = await self._read_capacity(planet, method)
            if seen["room"] is None or seen["room"] > 0 or time.monotonic() >= end:
                break
            self.bot.log("Sondage des Errants : aucune place de mission libre, attente du retour des Sondes.")
            for _ in range(ROOM_POLL_SECONDS):
                await self._guard()
                await asyncio.sleep(1)
        if seen["room"] == 0:
            raise GameUiError("plus de place de mission libre pour lancer des Sondes")
        return seen

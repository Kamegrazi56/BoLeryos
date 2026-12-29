"""Lecture directe des sous-zones de forage avec la session de l'univers courant."""

from __future__ import annotations

import math
import re
import string
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from .api_engine import universe_of
from .minings import RESOURCES
from .planets import GameUiError

if TYPE_CHECKING:
    from .miner import MiningPass

Scope = tuple[str, int]
ADDRESS = re.compile(r"[A-Z][0-9]{2} [0-9]{2} [0-9]{2}")
EXTRA_SCOPES = 4
MAX_PAGES = 12
HIDDEN_KINDS = [
    "PLANET", "PVE_PLANET", "FREE_SLOT", "EVENT_RUIN", "BREACH", "PVE_POINT", "KHARZUL_TARGET",
    "COMBAT_DEBRIS", "EXCAVATION_SITE", "EXCAVATION_HOSTILE_TARGET", "RELAY", "FEDERATION_LOCATION",
    "VELLAMBRE_COMPTOIR",
]


def scope_of(address: str) -> Scope:
    if not isinstance(address, str) or not ADDRESS.fullmatch(address):
        raise GameUiError("adresse illisible dans le relevé des secteurs")
    return address[0], int(address[1:3]) // 20


def position(row: dict) -> list:
    point = row.get("positionMilli")
    if not isinstance(point, list) or len(point) != 2 or not all(type(v) in (float, int) and math.isfinite(v) for v in point):
        raise GameUiError("position absente ou illisible dans le relevé des secteurs")
    return point


def validate_mines(rows: list, scope: Scope) -> dict[str, dict]:
    mines = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") != "MINING" or scope_of(row.get("address")) != scope:
            raise GameUiError("réponse de forage hors de la sous-zone demandée")
        position(row)
        if str(row.get("miningResourceType")).lower() not in RESOURCES:
            raise GameUiError("ressource inconnue dans la liste des mines")
        mines[row["address"]] = row
    return mines


class SectorReader:
    def __init__(self, miner: MiningPass, client: httpx.AsyncClient) -> None:
        self.miner = miner
        self.client = client
        self.contract: dict = {}
        self.centers: dict[str, list] = {}

    async def request(self, path: str, payload: dict | None = None) -> dict:
        await self.miner._guard()
        session = self.miner.bot.api_session
        slug = universe_of(session["base"]) if session else ""
        if not slug or not urlsplit(self.miner.page.url).path.startswith(f"/game/{slug}/"):
            raise GameUiError("session de l’univers indisponible pour les secteurs")
        url = session["base"] + path
        try:
            if payload is None:
                response = await self.client.get(url, headers=session["headers"])
            else:
                response = await self.client.post(url, headers=session["headers"], json={**self.contract, **payload})
            if response.status_code != 200:
                raise GameUiError(f"lecture des secteurs refusée (HTTP {response.status_code})")
            data = response.json()
        except (httpx.HTTPError, ValueError):
            raise GameUiError("lecture des secteurs impossible, connexion ou réponse illisible") from None
        if not isinstance(data, dict) or data.get("success") is not True:
            raise GameUiError("le jeu n’a pas confirmé le relevé des secteurs")
        return data

    async def start(self) -> None:
        atlas = (await self.request("/map/continuous/bootstrap")).get("atlas")
        if not isinstance(atlas, dict) or not atlas.get("topologyId") or not atlas.get("manifestHash"):
            raise GameUiError("références de la galaxie absentes")
        self.contract = {"contractVersion": 2, "topologyId": atlas["topologyId"], "manifestHash": atlas["manifestHash"]}
        for row in atlas.get("sectorLabels") or []:
            if isinstance(row, dict) and isinstance(row.get("letter"), str):
                self.centers[row["letter"]] = position(row)

    async def origin(self, address: str) -> dict:
        scope_of(address)
        data = await self.request("/map/continuous/search", {"query": address})
        for row in data.get("results") or []:
            if isinstance(row, dict) and row.get("address") == address and row.get("kind") == "ADDRESS":
                return {"address": address, "positionMilli": position(row)}
        raise GameUiError(f"position du départ {address} introuvable")

    async def mines(self, scope: Scope) -> list[dict]:
        letter, band = scope
        params = {"sessionId": str(uuid4()), "revision": 1, "scope": {"sector": letter, "bandIndex": band},
                  "hiddenKinds": HIDDEN_KINDS, "hiddenStrengths": []}
        found: dict[str, dict] = {}
        seen: set[str] = set()
        total = None
        for _ in range(MAX_PAGES):
            data = await self.request("/galaxy/sectors/list", params)
            if total is None:
                total = data.get("total")
            if type(total) is not int or data.get("total") != total or not isinstance(data.get("objects"), list):
                break
            found.update(validate_mines(data["objects"], scope))
            after = data.get("nextAfterRef")
            if after is None and len(found) == total:
                return list(found.values())
            if not isinstance(after, str) or not after or after in seen:
                break
            seen.add(after)
            params["afterRef"] = after
        raise GameUiError(f"liste des mines incomplète en {letter}, sous-zone {band + 1} ({len(found)} mine(s) lue(s))")


class SectorSearch:
    """Un relevé par passage, partagé par les places et les départs."""

    def __init__(self, miner: MiningPass, settings: dict, busy: set[str], preferred: list[str]) -> None:
        self.miner = miner
        self.settings = settings
        self.busy = busy
        self.preferred = preferred
        self.origins: dict[str, dict] = {}
        self.rows: list[dict] = []
        self.incomplete = False
        self.expanded = False

    def _choose(self, planets: list[str]) -> tuple[str, dict] | None:
        for planet in planets:
            origin = self.origins[planet]
            site = self.miner.choose_site([origin, *self.rows], planet, [],
                                          self.settings, self.busy, self.preferred)
            if site:
                return planet, site
        return None

    def _order(self, centers: dict[str, list]) -> list[Scope]:
        homes = [scope_of(row["address"]) for row in self.origins.values()]
        points = [position(row) for row in self.origins.values()]

        def rank(letter: str) -> float:
            if letter in centers:
                return min(math.dist(centers[letter], point) for point in points)
            return math.inf

        letters = sorted(string.ascii_uppercase, key=rank)
        order = list(homes)
        for letter in dict.fromkeys([home[0] for home in homes] + letters):
            bands = [band for sector, band in homes if sector == letter] or [2]
            order.extend((letter, b) for b in sorted(range(5), key=lambda i: min(abs(i - j) for j in bands)))
        return list(dict.fromkeys(order))

    async def _read(self, reader: SectorReader, scopes: list[Scope]) -> None:
        for scope in scopes:
            rows = await reader.mines(scope)
            self.rows.extend(rows)
            count = sum(row["address"] in self.busy for row in rows)
            letter, band = scope
            self.miner.bot.log(f"Forages · secteur {letter}{band*20:02d} à {letter}{band*20+19:02d} · "
                               f"{len(rows)} mine(s), {count} occupée(s) exclue(s).", event=True)

    async def find(self, planets: list[str]) -> tuple[str, dict] | None:
        if self.origins:
            site = self._choose(planets)
            if site or self.expanded:
                return site
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            reader = SectorReader(self.miner, client)
            await reader.start()
            if not self.origins:
                for planet in planets:
                    address = self.miner._coords(planet)
                    if not address:
                        raise GameUiError(f"coordonnées absentes pour {planet}, refaire le relevé des planètes")
                    self.origins[planet] = await reader.origin(address)
                homes = list(dict.fromkeys(scope_of(row["address"]) for row in self.origins.values()))
                homes.extend(scope_of(a) for a in self.preferred if ADDRESS.fullmatch(a))
                await self._read(reader, list(dict.fromkeys(homes)))
                site = self._choose(planets)
                if site:
                    return site
            self.expanded = True
            homes = {scope_of(row["address"]) for row in self.origins.values()}
            homes.update(scope_of(a) for a in self.preferred if ADDRESS.fullmatch(a))
            others = [scope for scope in self._order(reader.centers) if scope not in homes]
            start = self.miner.store.sector_cursor % len(others)
            await self._read(reader, (others[start:] + others[:start])[:EXTRA_SCOPES])
            self.miner.store.advance_sectors(self.settings, EXTRA_SCOPES)
            return self._choose(planets)

"""Moteur de jeu : la manière dont le bot lit l'état du jeu et agit dedans.

Le moteur `browser` pilote un vrai Chromium (il lit les pages, clique). Le moteur `api` (appels directs aux serveurs du jeu)
s'ajoute à côté, sans rien changer aux fonctionnalités :
elles demandent « lis les planètes » ou « construis », pas « clique ici ».

Chaque instance a son moteur, choisi dans ses préférences (`engine`). Un moteur dit quelles fonctionnalités il sait faire
(`supports`) : l'ordonnanceur n'en lance aucune qu'il ne sache pas faire, et le journal le dit au lieu d'échouer.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Iterator, Protocol, runtime_checkable

from .api_engine import BUILDING_IDS, UNIT_IDS, SessionChanged
from .economy_state import Production, TECH_IDS
from .planets import GameUiError, Interrupted

ENGINES = ("browser", "hybrid", "api")
DEFAULT_ENGINE = "browser"
ENGINE_LABELS = {
    "browser": "Navigateur : le bot lit et clique dans Chromium",
    "hybrid": "Hybride : lecture par l'API du jeu, actions dans Chromium",
    "api": "API seule (diagnostic) : lecture seule, aucune action",
}
# Pourquoi pas d'actions par l'API : le serveur du jeu refuse (HTTP 403, Cloudflare) la connexion WebSocket d'un client qui
# n'est pas le navigateur du jeu. Ce refus est respecté, pas contourné (voir docs/API-PROTOCOL.md).


@runtime_checkable
class GameEngine(Protocol):
    """Ce qu'un moteur sait faire. Les lectures sont indépendantes des fonctionnalités ; les actions (construire, recruter…)
    restent portées par chaque fonctionnalité tant qu'elles n'ont pas de version propre à un moteur."""

    kind: str

    def supports(self, feature_id: str) -> bool:
        """Le moteur sait-il exécuter cette fonctionnalité ?"""

    async def scan_planets(self) -> list:
        """Planètes du joueur (nom, coordonnées, stocks)."""

    async def scan_models(self) -> list[dict]:
        """Modèles de vaisseaux (nom, type, effectif de la planète affichée)."""

    async def read_inventory(self) -> tuple[list[dict], dict[str, int]]:
        """(planètes avec leurs niveaux de bâtiments, niveaux des recherches)."""

    async def read_production(self, feature: str, known: list[dict]) -> Production | None:
        """Effectifs par planète, ou None pour consulter les cartes du jeu."""


class BrowserEngine:
    """Moteur actuel : lit et agit à travers les pages du jeu dans Chromium. Il porte toutes les fonctionnalités."""

    kind = "browser"

    def __init__(self, planets_reader, models_reader, inventory_reader) -> None:
        self._planets = planets_reader
        self._models = models_reader
        self._inventory = inventory_reader

    def supports(self, feature_id: str) -> bool:
        return True

    async def scan_planets(self) -> list:
        return await self._planets.list_planets()

    async def scan_models(self) -> list[dict]:
        return await self._models.list_models()

    async def read_inventory(self) -> tuple[list[dict], dict[str, int]]:
        return await self._inventory.read()

    async def read_production(self, feature: str, known: list[dict]) -> Production | None:
        return None


def _complete_inventory(planets: list[dict], table: list[dict]) -> list[dict]:
    """Complète uniquement les cases absentes, par nom et adresse, jamais par position."""
    result = []
    for planet in planets:
        # Le jeu peut réordonner les colonnes ou afficher brièvement le tableau d'un autre univers.
        matches = [row for row in table if row.get("coords") and row["coords"] == planet.get("coords")
                   and row["name"] == planet["name"]]
        if len(matches) != 1:
            result.append(planet)
            continue
        row = matches[0]
        merged = {**planet, "units": {**row.get("units", {}), **planet.get("units", {})},
                  "levels": {**row.get("levels", {}), **planet.get("levels", {})}}
        if "stocks" not in planet and "stocks" in row:
            merged["stocks"] = row["stocks"]
        result.append(merged)
    return result


@dataclass
class _Group:
    units: frozenset[str] | None
    inventory: tuple[list[dict], dict[str, int]] | None = None
    browser: bool = False


@contextmanager
def economic_read(engine: GameEngine, *, units: frozenset[str] | None = None) -> Iterator[None]:
    """Un relevé par décision. Seuls les effectifs nécessaires justifient un complément à l'écran."""
    if not isinstance(engine, HybridEngine):
        yield
        return
    token = engine.group.set(_Group(units))
    try:
        yield
    finally:
        engine.group.reset(token)


def _needs_table(planets: list[dict], tech: dict, group: _Group | None) -> bool:
    units = group.units if group and group.units is not None else frozenset(UNIT_IDS.values())
    buildings = set(BUILDING_IDS.values())
    return (not set(TECH_IDS.values()).issubset(tech) or any(
        not buildings.issubset(p.get("levels", {})) or "stocks" not in p
        or not units.issubset(p.get("units", {})) for p in planets
    ))


class HybridEngine:
    """Lit l'état par l'API du jeu (sans ouvrir de page), agit par le navigateur. Si l'API ne répond pas (session pas encore
    reprise, jeton expiré), la lecture retombe sur le navigateur et le journal le dit : jamais de lecture inventée."""

    kind = "hybrid"

    def __init__(self, browser, api, on_fallback) -> None:
        self._browser = browser
        self._api = api
        self._on_fallback = on_fallback  # reçoit la phrase à écrire au journal
        self.group: ContextVar[_Group | None] = ContextVar("economic_read", default=None)

    def supports(self, feature_id: str) -> bool:
        return self._browser.supports(feature_id)  # les actions passent par le navigateur

    def _fallback(self, what: str, exc: GameUiError) -> None:
        if isinstance(exc, SessionChanged):
            raise Interrupted(str(exc)) from exc
        self._on_fallback(f"Lecture « {what} » par l'API impossible ({exc}). Lecture par le navigateur.")

    async def _read(self, what: str, api_read, browser_read):
        try:
            return await api_read()
        except GameUiError as exc:
            self._fallback(what, exc)
            return await browser_read()

    async def scan_planets(self) -> list:
        group = self.group.get()
        if not group:
            return await self._read("planètes", self._api.scan_planets, self._browser.scan_planets)
        try:
            planets, group.inventory = await self._api.scan_economy()
            return planets
        except GameUiError as exc:
            group.browser = True
            self._fallback("planètes et inventaire", exc)
            return await self._browser.scan_planets()

    async def scan_models(self) -> list[dict]:
        return await self._read("modèles", self._api.scan_models, self._browser.scan_models)

    async def read_inventory(self) -> tuple[list[dict], dict[str, int]]:
        group = self.group.get()
        if group and group.browser:
            return await self._browser.read_inventory()
        try:
            planets, tech = group.inventory if group and group.inventory else await self._api.read_inventory()
        except GameUiError as exc:
            self._fallback("inventaire", exc)
            return await self._browser.read_inventory()
        if not _needs_table(planets, tech, group):
            return planets, tech
        table, researches = await self._browser.read_inventory()
        # Les technologies sont communes à l'empire. Une autre partie ne doit jamais les compléter.
        if not any((p["name"], p.get("coords")) == (r["name"], r.get("coords")) for p in planets for r in table):
            raise Interrupted("les planètes du tableau ne correspondent pas au relevé de cet univers")
        return _complete_inventory(planets, table), {**researches, **tech}

    async def read_production(self, feature: str, known: list[dict]) -> Production | None:
        try:
            return await self._api.read_production(feature, known)
        except GameUiError as exc:
            self._fallback("effectifs du chantier", exc)
            return None


def describe_unsupported(engine: GameEngine, label: str) -> str:
    """Phrase du journal quand une fonctionnalité n'est pas faisable avec le moteur de l'instance."""
    return f"« {label} » n'est pas disponible avec le moteur « {engine.kind} » : rien n'a été fait"

"""Coûts et effets économiques estimés, indépendants du navigateur et des réglages.

Catalogue public d'Aleryos et wiki (production, énergie, stockage, population,
forage), vérifiés le 30/12/2026. Un prix lu à niveau égal prime sur le catalogue.
Les bonus individuels, les cases libres et le butin futur ne sont pas présumés.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, isfinite
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .optimisation_control import Order

from .constructions import BUILDINGS
from .populations import POPULATIONS
from .researches import RESEARCHES
from .roi import FER_EQUIVALENT, PRODUCERS, energy_use, production, research_multiplier

RESOURCES = ("fer", "cristal", "ether")
NAMES = dict(zip(RESOURCES, ("fer", "cristal", "éther")))
LABELS = {item.id: item.label for item in (*BUILDINGS, *RESEARCHES, *POPULATIONS)}
STORAGE = {"fer": ("hangar-de-fer", 60_000), "cristal": ("hangar-de-cristal", 40_000),
           "ether": ("cuve-d-ether", 30_000)}
SOLAR = "centrale-energetique"
IMPULSE = "centrale-a-impulsion"
ENERGY = "technologie-energie"
COMPUTER = "ordinateur-quantique"
LAB = "centre-de-recherche"
FACTORY = "usine-robot"
MATRIX = "matrice-de-coalescence"
INSTITUTE = "institut-de-formation"
IRON = "mine-de-fer"
CRYSTAL = "extracteur-de-cristal"
HOURS = 7 * 24

# Fer, cristal, éther. Les prix de recherche doublent à chaque niveau.
BUILD_COST = {
    IRON: (60, 15, 0), CRYSTAL: (48, 24, 0), "synthetiseur-d-ether": (225, 75, 0),
    SOLAR: (75, 30, 0), IMPULSE: (900, 360, 180), "hangar-de-fer": (10_000, 0, 0),
    "hangar-de-cristal": (10_000, 8_000, 0), "cuve-d-ether": (10_000, 8_000, 5_000),
    FACTORY: (200, 400, 30), LAB: (200, 400, 80), "chantier-spatial": (400, 200, 50),
    "caserne": (500, 500, 0), INSTITUTE: (300, 200, 20), MATRIX: (500_000, 500_000, 20_000),
    "tour-a-resonance": (120_000, 80_000, 30_000), "terraformeur": (50_000, 100_000, 50_000),
}
SCIENCE_COST = {
    COMPUTER: (400, 1000, 400), ENERGY: (200, 600, 200), "efficience-etherique": (1500, 1200, 4200),
    "technologie-hyperespace": (2000, 8000, 4000), "technologie-exploration": (8000, 4000, 4000),
    "forage-orbital": (9200, 4600, 4600), "ingenierie-miniere": (17_400, 5800, 3000),
    "extraction-du-fer": (3000, 500, 0), "extraction-cristalline": (3000, 4000, 0),
    "raffinement-de-l-ether": (9000, 4000, 1500), "infrastructures": (1000, 400, 50),
}
UNIT_COST = {
    "mineur": (300, 100, 0), "ingenieur": (300, 100, 100), "scientifique": (200, 300, 0),
    "rempart-de-fer": (3000, 6000, 250), "spectre-du-rift": (5000, 3000, 250),
    "surchargeur-plasmique": (10_000, 4500, 1200), "faucheur-cinetique": (4000, 3000, 250),
    "pilote": (1000, 200, 0), "technicien": (1000, 300, 0), "informaticien": (500, 1000, 0),
}
EXTRACTION = {LAB: 14, ENERGY: 14, COMPUTER: 12, "technologie-laser": 10}
FORAGE = {LAB: 12, ENERGY: 12, "technologie-laser": 12, "technologie-plasma": 10}
TRAVEL = {LAB: 8, ENERGY: 8, COMPUTER: 8}
REQUIRES = {
    LAB: {FACTORY: 2}, "caserne": {FACTORY: 2}, "chantier-spatial": {FACTORY: 2},
    INSTITUTE: {"caserne": 5}, MATRIX: {COMPUTER: 10, FACTORY: 10, LAB: 10},
    "terraformeur": {LAB: 10, ENERGY: 12}, IMPULSE: {SOLAR: 10, ENERGY: 6},
    "tour-a-resonance": {"infrastructures": 10, FACTORY: 10, ENERGY: 10, "systemes-d-armement": 10},
    COMPUTER: {LAB: 3}, ENERGY: {LAB: 3}, "technologie-hyperespace": TRAVEL,
    "technologie-exploration": {**TRAVEL, "technologie-hyperespace": 3},
    "forage-orbital": FORAGE, "ingenierie-miniere": {**FORAGE, "technologie-plasma": 16},
    "efficience-etherique": {LAB: 14, ENERGY: 14, "raffinement-de-l-ether": 12},
    "infrastructures": {LAB: 4, "alliages-de-coque": 2},
    **{p.research: EXTRACTION for p in PRODUCERS},
    "mineur": {INSTITUTE: 12, **{p.research: 10 for p in PRODUCERS}},
    "scientifique": {INSTITUTE: 2, LAB: 3}, "ingenieur": {INSTITUTE: 12, FACTORY: 12},
    "rempart-de-fer": {"caserne": 10, "alliages-de-coque": 10, "technologie-des-boucliers": 10},
    "spectre-du-rift": {"caserne": 11, "systemes-d-armement": 11},
    "surchargeur-plasmique": {"caserne": 13, "systemes-d-armement": 12, "technologie-plasma": 9},
    "faucheur-cinetique": {"caserne": 12, "systemes-d-armement": 12, COMPUTER: 10},
    **{k: {INSTITUTE: 5} for k in ("pilote", "technicien", "informaticien")},
}


def valid(value: object, maximum: int = 10**18) -> bool:
    return type(value) in (float, int) and 0 <= value <= maximum and isfinite(value)


def levels(data: dict) -> dict[str, int]:
    return {k: v for k, v in data.items() if k in LABELS and type(v) is int and 0 <= v <= 500}


def missing(key: str, known: dict) -> dict[str, int]:
    return {k: n for k, n in REQUIRES.get(key, {}).items() if known.get(k, -1) < n}


def price(key: str, level: int = 0, quantity: int = 1) -> dict[str, int]:
    if key in UNIT_COST:
        base, factor = UNIT_COST[key], quantity
    elif key in SCIENCE_COST:
        base, factor = SCIENCE_COST[key], 2**level
    else:
        base = BUILD_COST[key]
        growth = 1.5 if key in (IRON, CRYSTAL, "synthetiseur-d-ether", SOLAR) else 2
        factor = growth**level
    return {k: ceil(value * factor) for k, value in zip(RESOURCES, base) if value}


def value(cost: dict) -> float:
    return sum(v * FER_EQUIVALENT[k] for k, v in cost.items())


def subtract(stock: dict, cost: dict) -> dict:
    return {k: max(0, v - cost.get(k, 0)) for k, v in stock.items()}


def shortages(stock: dict, cost: dict) -> dict:
    return {k: ceil(v - stock[k]) for k, v in cost.items() if k in stock and v > stock[k]}


def number(n: float) -> str:
    return f"{n:,.0f}".replace(",", " ")


@dataclass(frozen=True)
class Advice:
    key: str
    target: int
    reason: str
    cost: dict[str, int]
    measured: bool = False

    def show(self, stock: dict, *, status: str = "", until: float | None = None) -> dict:
        lacks = shortages(stock, self.cost)
        if not status:
            status = "Stock inconnu" if self.cost.keys() - stock.keys() else "À financer" if lacks else "Finançable"
        return {
            "id": self.key, "label": LABELS[self.key], "target": self.target, "reason": self.reason,
            "cost": self.cost, "measured": self.measured, "status": status, "until": until, "lacks": lacks,
        }


def wait(reason: str, status: str = "À vérifier", until: float | None = None) -> dict:
    return {"id": None, "reason": reason, "status": status, "until": until}


@dataclass
class Planet:
    name: str
    buildings: dict[str, int]
    units: dict[str, int]
    stock: dict[str, float]
    cards: dict = field(default_factory=dict)
    objectives: list[str] = field(default_factory=list)
    troops: dict[str, tuple[int, str]] = field(default_factory=dict)
    reserved: str = ""
    building_end: float | None = None
    training: bool = False
    pending: bool = False
    returning: bool = False
    unknown_unit: str = ""
    stock_at: float | None = None
    stock_warning: str = ""
    priority: Order | None = None
    single_plant: bool = False
    building_jobs: list[dict] = field(default_factory=list)
    training_jobs: list[dict] = field(default_factory=list)
    training_end: float | None = None
    training_estimated: bool = False
    building_estimated: bool = False

    def request_units(self, key: str, amount: int, reason: str, *, fixed: bool = False) -> None:
        """Conserver la priorité du premier besoin, même si son effectif reste à relever."""
        if key not in self.units:
            if not self.troops and not self.unknown_unit:
                self.unknown_unit = key
            return
        quantity = amount if fixed else amount - self.units[key]
        if quantity > self.troops.get(key, (0, ""))[0]:
            self.troops[key] = (quantity, reason)

    def quote(self, key: str, level: int | None = None) -> tuple[dict[str, int], bool]:
        """Prix du prochain niveau ou d'une seule recrue. Ne jamais mélanger deux tarifs."""
        card = self.cards.get(key, {})
        cost = price(key, level or 0)
        read = card.get("costs") or {}
        if (card.get("level") == level and not card.get("pending") and isinstance(read, dict)
                and cost.keys() <= read.keys() <= set(RESOURCES)
                and all(valid(n) and n > 0 for n in read.values())):
            return {k: ceil(n) for k, n in read.items()}, True
        return cost, False

    def construction(self, key: str, reason: str) -> Advice:
        level = self.buildings[key]
        return Advice(key, level + 1, reason, *self.quote(key, level))

    def capacity(self, resource: str) -> int | None:
        key, base = STORAGE[resource]
        return base * 2**self.buildings[key] if key in self.buildings else None

    def too_small(self, cost: dict) -> str | None:
        return next((k for k, v in cost.items() if (cap := self.capacity(k)) is not None and v > cap), None)


def energy(buildings: dict, tech: dict) -> tuple[float, float]:
    sun, pulse = buildings.get(SOLAR, 0), buildings.get(IMPULSE, 0)
    science, saving = tech.get(ENERGY, 0), tech.get("efficience-etherique", 0)
    made = 20 * sun * 1.13**sun * (1 + .03 * science)
    if pulse:
        # Éviter les puissances démesurées d'un relevé incohérent.
        made += 30 * pulse * (1.05 + .01 * science)**min(pulse, 200) * (1 + .03 * science + .04 * saving)
    used = sum(energy_use(p, buildings.get(p.building, 0)) for p in PRODUCERS)
    return made, used


def output(buildings: dict, tech: dict, miners: int) -> dict[str, float]:
    made, used = energy(buildings, tech)
    efficiency = min(1., made / used) if used else 1.
    result = {}
    for p in PRODUCERS:
        bonus = research_multiplier(p, tech) + min(1_000_000, miners) * .000002
        result[p.resource] = production(p, buildings.get(p.building, 0)) * bonus * efficiency
    pulse = buildings.get(IMPULSE, 0)
    result["ether"] = max(0., result["ether"] - 12 * pulse * 1.1**(pulse - 1))
    return result

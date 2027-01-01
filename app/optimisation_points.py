"""Comparer les points accessibles en sept jours, sans créditer les stocks du gain futur."""

from __future__ import annotations

from dataclasses import dataclass
from math import floor

from .optimisation_rules import (
    BUILD_COST, HOURS, IMPULSE, RESOURCES, SCIENCE_COST, SOLAR, UNIT_COST,
    Advice, Planet, output, shortages, valid,
)
from .roi import PRODUCER_IDS


@dataclass(frozen=True)
class Forecast:
    direct: float
    potential: float
    hours: float

    def efficiency(self, cost: dict) -> float:
        """Points par millier de ressources réellement nécessaires à l'achat."""
        return (self.direct + self.potential) * 1000 / max(1, sum(cost.values()))

    def display(self) -> dict:
        return {"points_7d": round(self.direct, 2), "extra_7d": round(self.potential, 2)}


def points(key: str, target: int) -> float:
    """Valeur catalogue du seul niveau supplémentaire ou du lot, hors remises."""
    if key in UNIT_COST:
        return sum(UNIT_COST[key]) * target / 1000
    base = SCIENCE_COST.get(key) or BUILD_COST[key]
    factor = 1.5 if key in PRODUCER_IDS or key == SOLAR else 1.7 if key == IMPULSE else 2
    return sum(floor(n * factor ** (target - 1)) for n in base) / 1000


def funding_hours(funds: dict, cost: dict, rates: dict) -> float:
    if cost.keys() - funds.keys():
        return float("inf")
    return max((n / rates[k] if rates[k] else float("inf") for k, n in shortages(funds, cost).items()),
               default=0.)


def duration(p: Planet, choice: Advice) -> float:
    card = p.cards.get(choice.key, {})
    seconds = card.get("duration_s")
    if not valid(seconds) or card.get("pending"):
        return 0.
    if choice.key in UNIT_COST:
        return seconds * choice.target / 3600
    return seconds / 3600 if card.get("level", choice.target - 1) == choice.target - 1 else 0.


def production_gain(p: Planet, tech: dict, choice: Advice) -> float:
    miners = p.units.get("mineur", 0)
    before = output(p.buildings, tech, miners)
    if choice.key in SCIENCE_COST:
        after = output(p.buildings, tech | {choice.key: choice.target}, miners)
    elif choice.key == "mineur":
        after = output(p.buildings, tech, miners + choice.target)
    else:
        after = output(p.buildings | {choice.key: choice.target}, tech, miners)
    return sum(after[k] - before[k] for k in RESOURCES if p.stock.get(k, 0) < (p.capacity(k) or float("inf")))


def forecast(p: Planet, tech: dict, funds: dict, choice: Advice, *, empire: list[Planet] | None = None,
             work: Advice | None = None) -> Forecast:
    rates = output(p.buildings, tech, p.units.get("mineur", 0))
    hours = funding_hours(funds, choice.cost, rates) + duration(p, choice)
    if hours > HOURS:
        return Forecast(0, 0, hours)
    left = HOURS - hours
    if choice.key in ("ingenieur", "scientifique"):
        # Seuls les travaux à venir profitent d'un spécialiste. Valoriser le temps
        # libéré au rythme de la production locale, dans les limites de la semaine.
        workload = duration(p, work) if work and choice.key == "ingenieur" else left
        remaining = 1 - min(500_000, p.units.get(choice.key, 0)) * .0000012
        saved = min(left, workload) * min(choice.target * .0000012, remaining - .4) / remaining
        extra = sum(rates.values()) * max(0., saved)
    elif choice.key in UNIT_COST and choice.key != "mineur":
        extra = 0.
    else:
        extra = sum(production_gain(site, tech, choice) for site in empire or [p]) * left
    return Forecast(points(choice.key, choice.target), extra / 1000, hours)

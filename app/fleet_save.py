"""Décisions Fleet Save pour une flotte à quai, sans action dans le jeu."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import Literal

from . import planning
from .transport_ships import fit_cargo


def combat_departure(now: datetime, bot_hours: dict, play_hours: dict, *,
                     bot_on: bool, threatened: bool, manual: bool) -> Literal["attaque", "manuel", "automatique"] | None:
    """L'alerte sur la planète de départ prime sur le créneau de jeu."""
    active = bot_on and planning.state(bot_hours, now)["active"]
    if active and threatened:
        return "attaque"
    if manual:
        return "manuel"
    if not active or (play_hours["enabled"] and planning.state(play_hours, now)["active"]):
        return None
    return "automatique"


def reserve_needed(now: datetime, bot_hours: dict, finish: float | None, threshold_minutes: int) -> bool:
    """Une interruption, même suivie d'une reprise avant la fin du chantier, annule la réserve."""
    if finish is None or not 0 < finish - now.timestamp() <= threshold_minutes * 60:
        return False
    if not bot_hours["enabled"]:
        return True
    # Deux plages contiguës ou qui se chevauchent ne produisent pas de passage sur OFF.
    cursor = now
    while cursor.timestamp() <= finish:
        current = planning.state(bot_hours, cursor)
        if not current["active"] or current["until"].timestamp() <= cursor.timestamp():
            return False
        cursor = current["until"]
    return True


def cargo(stocks: dict[str, int], room: int, next_cost: dict[str, int], *,
          reserve: bool) -> dict[str, int]:
    """Stocks après déchargement et achats, coût total du prochain bâtiment."""
    keep = next_cost if reserve else {}
    wanted = {name: qty - keep.get(name, 0) for name, qty in stocks.items() if qty > keep.get(name, 0)}
    return fit_cargo(wanted, max(0, room))


def reduced_cargo(wanted: dict[str, int], volume: int) -> dict[str, int]:
    """Répartit un volume réduit sans entamer les réserves, même pour une seule unité."""
    total = sum(wanted.values())
    if volume <= 0 or not total:
        return {}
    if volume >= total:
        return dict(wanted)
    amounts = {key: qty * volume // total for key, qty in wanted.items()}
    # Les arrondis ne doivent pas fausser le volume testé dans le formulaire.
    order = sorted(wanted, key=lambda key: wanted[key] * volume % total, reverse=True)
    for key in order[:volume - sum(amounts.values())]:
        amounts[key] += 1
    return {key: qty for key, qty in amounts.items() if qty}


def deployment_counts(fleets: list[dict], origin: str, target: str) -> Counter[int | None]:
    """Compter par effectif sur le trajet exact, sans dépendre du compte à rebours."""
    counts: Counter[int | None] = Counter()
    for fleet in fleets:
        if (fleet["kind"] != "Déploiement" or fleet["origin"].get("coords") != origin
                or fleet["destination"].get("coords") != target):
            continue
        # Sur Kael, le nombre est parfois intégré à « DéploiementFlotte·1 UArrivée ».
        units = fleet.get("units") or fleet.get("text", "")
        match = re.search(r"(?:^|Flotte\s*·\s*)(\d[\d\s]*)\s*U", units)
        count = int("".join(match[1].split())) if match else None
        counts[count] += 1
    return counts


def new_deployment(before: list[dict], after: list[dict], origin: str, target: str, units: int) -> bool:
    expected = deployment_counts(before, origin, target)
    expected[units] += 1
    return deployment_counts(after, origin, target) == expected

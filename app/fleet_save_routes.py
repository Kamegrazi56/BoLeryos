"""Choix des trajets Fleet Save en secondes réelles, planning en heure de Paris."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import planning

TOLERANCE = 300
# Laisser trois minutes pour la lecture des Capteurs et le contrôle avant livraison.
LEAD = 180


@dataclass(frozen=True)
class Route:
    target: str
    seconds: float
    recall: float | None = None


def local(at: float) -> datetime:
    return datetime.fromtimestamp(at, planning.TIMEZONE)


def allowed(hours: dict, at: float) -> bool:
    return all(planning.state(hours, local(at + offset))["active"] for offset in (0, 60))


def return_time(hours: dict, first: float, last: float, margin: int) -> float | None:
    """Dernière arrivée compatible, marge d'avance du rappel comprise."""
    if last < first:
        return None
    if not hours["enabled"]:
        return last
    windows = planning.windows(hours, local(last).date() - timedelta(days=9), 10)
    for start, end in reversed(windows):
        at = min(last, end.timestamp() - 61)
        if at >= max(first, start.timestamp() + margin + 10) and allowed(hours, at):
            return at
    return None


def choose(routes: list[Route], hours: dict, now: float, deadline: float | None,
           requested: float | None, margin: int, occupied: set[str]) -> Route | None:
    """Un vol direct prime. Pour une heure explicite, tolérer cinq minutes d'écart."""
    if not planning.state(hours, local(now))["active"]:
        return None
    limit = requested + TOLERANCE if requested else deadline or float("inf")
    earliest = requested - TOLERANCE if requested else now
    direct = [r for r in routes if earliest <= now + r.seconds <= limit and allowed(hours, now + r.seconds)]
    if direct:
        if requested:
            return min(direct, key=lambda r: abs(now + r.seconds - requested))
        return max(direct, key=lambda r: r.seconds)
    choices = []
    for route in routes:
        if route.target in occupied:
            continue
        latest = min(requested or limit, now + 2 * (route.seconds - LEAD))
        at = return_time(hours, max(now + 2 * LEAD, earliest), latest, margin)
        if at is not None:
            choices.append(Route(route.target, route.seconds, at))
    return max(choices, key=lambda r: (r.recall, r.seconds), default=None)

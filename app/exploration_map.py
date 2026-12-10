"""Exploration : positions sur la carte (brèche la plus proche d'une planète), séparées de `explorer.py` pour garder des fichiers courts."""

from __future__ import annotations

import math
import re

# Secours : unités de carte par pas d'adresse (X, Y), mesurées sur le vrai jeu (5,16 à 5,30 et 4,35 à 4,69 selon la région).
FORMULA_SCALE = (5.2, 4.5)
ADDRESS_RE = re.compile(r"^([A-Z])(\d)(\d) (\d{2}) (\d{2})$")


# ------------------------------------------------------------------------------ positions
def parse_address(address: str | None) -> tuple[str, int, int, int, int] | None:
    """« M69 38 06 » → ("M", 6, 9, 38, 6) : zone, rangée, colonne, puis position dans la case."""
    m = ADDRESS_RE.match((address or "").strip())
    return (m.group(1), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5))) if m else None


def formula_position(address: str) -> tuple[str, float, float] | None:
    """Position estimée dans sa zone (secours) : X = colonne × 100 + 1er nombre, Y = rangée × 100 + 2e nombre, mis à l'échelle."""
    parts = parse_address(address)
    if parts is None:
        return None
    letter, row, col, n1, n2 = parts
    return letter, (col * 100 + n1) * FORMULA_SCALE[0], (row * 100 + n2) * FORMULA_SCALE[1]


def formula_distance(a: str, b: str) -> float | None:
    """Distance estimée entre deux adresses de la même zone ; None si les zones diffèrent (disposition des lettres inconnue)."""
    pa, pb = formula_position(a), formula_position(b)
    if pa is None or pb is None or pa[0] != pb[0]:
        return None
    return math.hypot(pa[1] - pb[1], pa[2] - pb[2])


def nearest_from_objects(objects: list, planet_address: str | None, bounds) -> dict | None:
    """Brèche la plus proche dans une fenêtre DETAIL de la carte, par les positions réelles envoyées par le serveur."""
    breaches = [o for o in objects if isinstance(o, dict) and o.get("kind") == "BREACH" and o.get("address")
                and isinstance(o.get("positionMilli"), list) and len(o["positionMilli"]) == 2]
    if not breaches:
        return None
    own = next((o for o in objects if isinstance(o, dict) and planet_address and o.get("address") == planet_address
                and isinstance(o.get("positionMilli"), list) and len(o["positionMilli"]) == 2), None)
    if own is not None:
        px, py = own["positionMilli"][0] / 1000, own["positionMilli"][1] / 1000
    elif isinstance(bounds, list) and len(bounds) == 2:  # la fenêtre est centrée sur la planète
        px, py = (bounds[0][0] + bounds[1][0]) / 2000, (bounds[0][1] + bounds[1][1]) / 2000
    else:
        return None

    def distance(o: dict) -> float:
        return math.hypot(o["positionMilli"][0] / 1000 - px, o["positionMilli"][1] / 1000 - py)

    best = min(breaches, key=distance)
    return {"address": best["address"], "x": best["positionMilli"][0] / 1000, "y": best["positionMilli"][1] / 1000,
            "distance": round(distance(best), 1), "source": "carte"}

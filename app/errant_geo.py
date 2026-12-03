"""Errants regroupés par planète du joueur : place de chaque secteur (lettre) sur la carte, distances, groupes.

Relevé sur le vrai jeu (Asterion, 2026-12-03) : la galaxie est un cercle ; les secteurs (lettres) y sont posés à des endroits
différents, et une adresse « I27 62 39 » est une position dans son secteur : X = colonne × 100 + 1er nombre, Y = rangée × 100 + 2e nombre
(vérifié sur 4 planètes du secteur I : environ 5 unités de carte par pas en X, 4,4 en Y). La formule seule ne vaut donc que dans un
secteur ; pour comparer deux secteurs, le bot apprend la place de chaque lettre à partir des positions réelles de la carte
(`positionMilli`, lues sur les réponses du jeu) : c'est le « calibrage ». Il est gardé dans `errants.json` (même galaxie sur tous les univers).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from statistics import median

ADDRESS_RE = re.compile(r"^([A-Z])(\d)(\d) (\d{2}) (\d{2})$")  # même forme que dans explorer.py (module léger : pas d'import du navigateur)

SCALE_RANGE = (2.0, 10.0)  # unités de carte par pas d'adresse : en dehors, la régression est jugée absurde (mesures vues : 4,3 à 5,3)
MAX_RESIDUAL = 60.0  # écart moyen (unités de carte) au-delà duquel le calibrage est refusé


def units(address: str | None) -> tuple[str, int, int] | None:
    """« I27 62 39 » → ("I", 762, 239) : secteur, X et Y en pas d'adresse ; None si l'adresse est illisible."""
    match = ADDRESS_RE.match((address or "").strip())
    if match is None:
        return None
    row, col, n1, n2 = (int(match[i]) for i in (2, 3, 4, 5))
    return match[1], col * 100 + n1, row * 100 + n2


def samples_from_objects(objects: list, center: tuple[str, list] | None = None) -> list[tuple[str, float, float]]:
    """Couples (adresse, x, y) lus sur les objets d'une fenêtre de carte ; `center` = (adresse visée, bornes) ajoute le centre de la
    fenêtre quand l'objet visé n'y figure pas (filtre de carte qui le masque)."""
    out: list[tuple[str, float, float]] = []
    for o in objects:
        pos = o.get("positionMilli") if isinstance(o, dict) else None
        if isinstance(pos, list) and len(pos) == 2 and units(o.get("address")) is not None:
            out.append((o["address"], pos[0] / 1000, pos[1] / 1000))
    if center and all(a != center[0] for a, _, _ in out) and units(center[0]) is not None:
        b = center[1]
        if isinstance(b, list) and len(b) == 2:
            out.append((center[0], (b[0][0] + b[1][0]) / 2000, (b[0][1] + b[1][1]) / 2000))
    return out


@dataclass
class Geometry:
    """Échelle (unités de carte par pas d'adresse, signe compris) et origine de chaque secteur."""
    scale: tuple[float, float]
    origins: dict[str, tuple[float, float]]
    residual: float = 0.0

    def position(self, address: str | None) -> tuple[float, float] | None:
        u = units(address)
        if u is None or u[0] not in self.origins:
            return None
        ox, oy = self.origins[u[0]]
        return ox + self.scale[0] * u[1], oy + self.scale[1] * u[2]

    def to_dict(self) -> dict:
        return {"scale": list(self.scale), "origins": {k: list(v) for k, v in self.origins.items()}, "residual": self.residual}

    @staticmethod
    def from_dict(raw) -> "Geometry | None":
        try:
            scale = (float(raw["scale"][0]), float(raw["scale"][1]))
            origins = {str(k): (float(v[0]), float(v[1])) for k, v in raw["origins"].items()}
            return Geometry(scale, origins, float(raw.get("residual", 0.0))) if origins else None
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            return None


def _group(samples: list[tuple[str, float, float]]) -> dict[str, list[tuple[float, float, float, float]]]:
    """Mesures par secteur : (X, Y en pas d'adresse, x, y en unités de carte), un seul exemplaire par adresse."""
    groups: dict[str, dict[str, tuple[float, float, float, float]]] = {}
    for address, x, y in samples:
        u = units(address)
        if u is not None:
            groups.setdefault(u[0], {})[address] = (u[1], u[2], x, y)
    return {k: list(v.values()) for k, v in groups.items()}


def estimate_scale(samples: list[tuple[str, float, float]]) -> tuple[float, float] | None:
    """Échelle (X, Y) par régression, secteur par secteur (le décalage propre à chaque secteur est retiré) ; None si les mesures
    ne la déterminent pas ou donnent une valeur absurde."""
    num, den = [0.0, 0.0], [0.0, 0.0]
    for rows in _group(samples).values():
        if len(rows) < 2:
            continue
        for axis in (0, 1):
            mean_u = sum(r[axis] for r in rows) / len(rows)
            mean_p = sum(r[2 + axis] for r in rows) / len(rows)
            num[axis] += sum((r[axis] - mean_u) * (r[2 + axis] - mean_p) for r in rows)
            den[axis] += sum((r[axis] - mean_u) ** 2 for r in rows)
    if not den[0] or not den[1]:
        return None
    scale = (num[0] / den[0], num[1] / den[1])
    return scale if all(SCALE_RANGE[0] <= abs(s) <= SCALE_RANGE[1] for s in scale) else None


def fit(samples: list[tuple[str, float, float]], scale: tuple[float, float] | None = None,
        known: Geometry | None = None) -> Geometry | None:
    """Calibrage : place de chaque secteur vu dans les mesures. L'échelle est réestimée ; à défaut, `scale` ou celle de `known`.
    Les secteurs de `known` que les mesures ne couvrent pas sont conservés. None si l'échelle est indéterminée ou si les mesures
    se contredisent."""
    scale = estimate_scale(samples) or scale or (known.scale if known else None)
    if scale is None:
        return None
    origins: dict[str, tuple[float, float]] = dict(known.origins) if known else {}
    errors: list[float] = []
    for letter, rows in _group(samples).items():
        ox = median(r[2] - scale[0] * r[0] for r in rows)
        oy = median(r[3] - scale[1] * r[1] for r in rows)
        errors += [math.hypot(r[2] - ox - scale[0] * r[0], r[3] - oy - scale[1] * r[1]) for r in rows]
        origins[letter] = (ox, oy)
    residual = sum(errors) / len(errors) if errors else 0.0
    return Geometry(scale, origins, round(residual, 1)) if residual <= MAX_RESIDUAL else None


def _nearest(address: str, mine: list[dict], geometry: Geometry) -> tuple[dict, float] | None:
    here = geometry.position(address)
    best: tuple[dict, float] | None = None
    for planet in mine:
        there = geometry.position(planet.get("coords"))
        if here is None or there is None:
            continue
        d = math.hypot(here[0] - there[0], here[1] - there[1])
        if best is None or d < best[1]:
            best = (planet, d)
    return best


def group_by_planet(errants: list[dict], mine: list[dict], geometry: Geometry | None) -> dict:
    """Chaque planète d'Errant est rangée sous la planète du joueur la plus proche (un Errant apparaît donc une fois par planète).
    `errants` : relevé déjà classé (rang, points) ; `mine` : [{"name", "coords"}]. Les planètes sans position calculable
    vont dans `unknown`."""
    groups = {p["name"]: {"planet": p["name"], "coords": p.get("coords") or "", "entries": []} for p in mine if p.get("name")}
    unknown: list[dict] = []
    for e in errants:
        for place in e["planets"]:
            found = _nearest(place["address"], mine, geometry) if geometry else None
            entry = {"name": e["name"], "rank": e["rank"], "faction": e["faction"], "points": e["points"],
                     "planet": place["planet"], "address": place["address"]}
            if found is None:
                unknown.append(entry)
            else:
                groups[found[0]["name"]]["entries"].append({**entry, "distance": round(found[1], 1)})
    for g in groups.values():
        g["entries"].sort(key=lambda x: (x["rank"], x["distance"]))  # rang = classement par points, déjà calculé
    return {"planets": [g for g in groups.values()], "unknown": unknown, "calibrated": geometry is not None,
            "residual": geometry.residual if geometry else None}

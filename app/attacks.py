"""Alerte d'attaque : repérer dans les Capteurs interstellaires les attaques qui visent une planète du joueur.

Ce qui est vérifié sur le vrai jeu (Kael, 05/12) : chaque mouvement est une carte dont la première ligne est le type de
mission (« Transport », « Sonde »…), avec origine et destination (nom du lieu + adresse). NON VÉRIFIÉ : le texte exact d'une
carte d'attaque entrante (aucune n'était visible pendant le relevé) ; on la reconnaît donc au mot « attaque » dans son type,
comme l'onglet « Attaques » du panneau. L'espionnage (sondes, drones) n'est pas une attaque et ne déclenche rien.
"""

from __future__ import annotations

import re
import time

from .fleets import when

ATTACK = re.compile(r"attaque", re.I)
SAME_ARRIVAL_SECONDS = 120  # même mouvement relu : son heure d'arrivée estimée bouge de quelques secondes d'un relevé à l'autre


def incoming_attacks(fleets: list[dict], own_coords: set[str]) -> list[dict]:
    """Attaques du relevé qui visent une planète du joueur et ne partent pas d'une de ses planètes.

    Sans liste de planètes (scan pas encore fait), on ne peut pas juger le sens : on garde toutes les attaques, car une
    alerte en trop vaut mieux qu'une attaque manquée."""
    found = []
    for fleet in fleets:
        if not ATTACK.search(fleet.get("kind") or ""):
            continue
        origin = (fleet.get("origin") or {}).get("coords", "")
        target = (fleet.get("destination") or {}).get("coords", "")
        if own_coords and (target not in own_coords or origin in own_coords):
            continue
        found.append(fleet)
    return found


class AlertMemory:
    """Attaques déjà signalées, pour n'envoyer qu'un message par attaque (en mémoire : un redémarrage du bot repart de zéro)."""

    def __init__(self) -> None:
        self._seen: dict[str, list[float]] = {}  # trajet → heures d'arrivée déjà signalées

    def is_new(self, fleet: dict) -> bool:
        arrival = fleet.get("arrival_at")
        known = self._seen.get(fleet["key"], [])
        if arrival is None:
            return not known  # heure illisible : une seule alerte par trajet
        return all(abs(arrival - old) > SAME_ARRIVAL_SECONDS for old in known)

    def remember(self, fleet: dict) -> None:
        arrival = fleet.get("arrival_at")
        if arrival is not None:
            self._seen.setdefault(fleet["key"], []).append(arrival)
        else:
            self._seen.setdefault(fleet["key"], [])

    def forget_over(self, now: float | None = None) -> None:
        """Oublie les attaques arrivées depuis plus d'une heure (la mémoire ne grossit pas)."""
        limit = (time.time() if now is None else now) - 3600
        for key in list(self._seen):
            self._seen[key] = [a for a in self._seen[key] if a > limit]
            if not self._seen[key]:
                del self._seen[key]


def _place(side: dict) -> str:
    name, coords = side.get("name", ""), side.get("coords", "")
    return f"{name} ({coords})" if name and coords else name or coords or "lieu inconnu"


def alert_text(fleet: dict, now: float | None = None) -> str:
    """Message Discord pour une attaque entrante (une phrase par information, lisible sur téléphone)."""
    now = time.time() if now is None else now
    lines = [f"⚠️ Attaque en approche : de {_place(fleet.get('origin') or {})} vers {_place(fleet.get('destination') or {})}."]
    if fleet.get("units"):
        lines.append(f"Force : {fleet['units']}.")
    arrival = fleet.get("arrival_at")
    if arrival is not None:
        minutes = max(0, round((arrival - now) / 60))
        lines.append(f"Arrivée vers {when(arrival)} (dans environ {minutes} min).")
    return "\n".join(lines)

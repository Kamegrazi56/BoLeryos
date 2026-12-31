"""Données économiques de l'univers. Les identifiants du jeu ne dépendent pas de sa traduction."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from .numbers import norm
from .planets import GameUiError


QUEUE_FIELDS = {
    "constructionQueue": "", "activeConstruction": "building", "activeResearch": "tech", "activeShipyard": "yard",
}

TECH_IDS = {
    "ordinateur": "ordinateur-quantique", "energie": "technologie-energie",
    "efficienceEtherique": "efficience-etherique", "technologieHyperespace": "technologie-hyperespace",
    "technologieExploration": "technologie-exploration", "forageOrbital": "forage-orbital",
    "ingenierieMiniere": "ingenierie-miniere", "extractionFer": "extraction-du-fer",
    "extractionCristal": "extraction-cristalline", "raffinementEther": "raffinement-de-l-ether",
    "infrastructure": "infrastructures", "espionnage": "technologie-d-espionnage",
    "laser": "technologie-laser", "ions": "technologie-ionique", "plasma": "technologie-plasma",
    "reacteurCombustion": "reacteur-a-combustion", "reacteurImpulsion": "reacteur-a-impulsion",
    "propulsionHyperespace": "propulsion-hyperespace", "armes": "systemes-d-armement",
    "coque": "alliages-de-coque", "bouclier": "technologie-des-boucliers",
    "virusPiliers": "virus-des-piliers", "champForcePiliers": "champ-de-force-des-piliers",
}
DEVICE_IDS = {
    "sp_probe": "sonde-spatiale", "sp_ground_probe": "drone-terrestre",
    "sp_transporter_s": "petit-transporteur", "sp_transporter_l": "grand-transporteur",
    "sp_recycler_i": "recycleur-i", "sp_recycler_ii": "recycleur-ii",
    "sp_orbital_drill": "foreuse-orbitale", "sp_mining_shuttle": "navette-de-forage",
}
PART_IDS = {
    "infra_chasseur": "chasseur", "infra_intercepteur": "intercepteur", "infra_transporteur": "transporteur",
    "infra_escorteur": "escorteur", "infra_navette": "navette", "infra_fregate": "fregate",
    "infra_corvette": "corvette", "infra_croiseur": "croiseur", "infra_croiseur_lourd": "croiseur-lourd",
    "infra_cuirasse": "cuirasse", "infra_destroyer": "destroyer",
    "hangar_light": "hangar-leger", "hangar_medium": "hangar-moyen", "hangar_heavy": "hangar-lourd",
    "weapon_fire_station": "station-de-tir", "weapon_laser": "canon-laser", "weapon_iem_missile": "missile-iem",
    "weapon_plasma_cannon": "canon-a-plasma", "weapon_plasma_beam": "rayon-plasma",
    "weapon_disrupteur": "disrupteur", "weapon_monarch_cannon": "canon-des-monarques",
    "weapon_monarch_beam": "rayon-des-monarques", "hull_small": "coque-a-faible-densite",
    "hull_medium": "coque-a-densite-moyenne", "hull_heavy": "coque-haute-densite",
    "hull_monarch": "coque-des-monarques", "shield_small": "petit-bouclier", "shield_large": "grand-bouclier",
    "shield_monarch": "bouclier-des-monarques", "engine_turbo": "turboreacteur", "engine_stato": "statoreacteur",
    "engine_prop_propergol": "propulseur-a-propergol", "engine_prop_hybride": "propulseur-hybride",
    "engine_prop_ionique": "propulseur-ionique", "engine_prop_photonique": "propulseur-photonique",
    "engine_prop_nuc_therm": "propulseur-nuc-therm", "engine_anti_matiere": "reacteur-antimatiere",
}


def integer(n: object, maximum: int = 10**18) -> bool:
    return type(n) in (int, float) and 0 <= n <= maximum and int(n) == n


def research_levels(state: dict) -> dict[str, int]:
    tech = state.get("techs")
    if not isinstance(tech, dict):
        return {}
    return {key: int(tech[raw]) for raw, key in TECH_IDS.items() if integer(tech.get(raw), 500)}


def checked_planets(state: dict) -> list[dict]:
    """Un doublon rend le rapprochement avec les réglages par nom dangereux."""
    rows = state.get("planets")
    if not isinstance(rows, list) or not rows:
        raise GameUiError("l'API n'a renvoyé aucune planète")
    names, coords, ids = set(), set(), set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("spatialLocation"), dict):
            raise GameUiError("fiche de planète incomplète")
        name, coord, uid = row.get("name"), row["spatialLocation"].get("address"), row.get("id")
        if (not isinstance(name, str) or not norm(name) or not isinstance(coord, str)
                or not re.fullmatch(r"[A-Z]\d{2} \d{2} \d{2}", coord)
                or norm(name) in names or coord in coords):
            raise GameUiError("nom ou adresse de planète absent ou ambigu")
        if uid is not None:
            if not isinstance(uid, str) or not uid or uid in ids:
                raise GameUiError("identifiant de planète invalide ou en double")
            ids.add(uid)
        names.add(norm(name))
        coords.add(coord)
    return rows


def queue_ends(planet: dict) -> dict[str, float]:
    """Convertit les fins de file et des travaux actifs en secondes, sans les ajouter au stock."""
    ends: dict[str, float] = {}
    now = time.time()
    for line in queue_lines(planet):
        key, end = line.get("type"), line.get("finishTime")
        if key in ("building", "unit", "tech") and integer(end) and end > now * 1000:
            ends[key] = max(ends.get(key, 0), end / 1000)
    return ends


def _json_type(value: object) -> str:
    """Un diagnostic de format ne doit jamais reprendre la valeur reçue du jeu."""
    return {dict: "objet", list: "liste", str: "texte", bool: "booléen", int: "nombre", float: "nombre",
            type(None): "null"}.get(type(value), "type inconnu")


def queue_lines(planet: dict) -> list[dict]:
    """Un travail peut figurer dans la file et parmi les travaux actifs. Ne jamais additionner ces listes."""
    lines = []
    for field, category in QUEUE_FIELDS.items():
        rows = planet.get(field)
        # Comme le client du jeu, ignorer uniquement la liste absente ou nulle, jamais les autres files.
        if rows is None:
            continue
        if not isinstance(rows, list):
            raise GameUiError(f"file de production illisible ({field}, {_json_type(rows)} au lieu d’une liste)")
        for row in rows:
            if not isinstance(row, dict):
                raise GameUiError(f"file de production illisible ({field}, entrée de type {_json_type(row)})")
            if row.get("planetId", planet.get("id")) != planet.get("id"):
                raise GameUiError(f"file de production incohérente ({field}, planète différente)")
            kind = row.get("type", category)
            if not isinstance(kind, str) or not kind.strip():
                raise GameUiError(f"file de production illisible ({field}, type de travail absent ou invalide)")
            if kind in ("ship", "component", "special", "yard"):
                item = row.get("id")
                if not isinstance(item, str) or not item.strip():
                    raise GameUiError(f"file de production illisible ({field}, article absent ou invalide)")
            lines.append({**row, "type": kind})
    return lines


def pending_until(row: dict, category: str, now: float) -> float | None:
    ends = row.get("queue_ends")
    end = ends.get(category) if isinstance(ends, dict) else None
    return end if type(end) in (float, int) and now < end < 10**11 else None


def model_names(planets: list[dict]) -> dict[str, str]:
    """Un modèle est répété sur plusieurs planètes. Une seule ligne par identifiant."""
    names: dict[str, str] = {}
    for planet in planets:
        entries = planet.get("shipModels", [])
        if not isinstance(entries, list):
            raise GameUiError("catalogue des modèles illisible")
        for model in entries:
            if not isinstance(model, dict):
                raise GameUiError("modèle illisible")
            key, name = model.get("id"), model.get("name")
            if not isinstance(key, str) or not key or not isinstance(name, str) or not norm(name):
                raise GameUiError("modèle sans identifiant ou nom")
            if names.setdefault(key, name) != name:
                raise GameUiError("nom de modèle incohérent")
    if len(set(map(norm, names.values()))) != len(names):
        raise GameUiError("plusieurs modèles portent le même nom")
    return names


@dataclass(frozen=True)
class Production:
    counts: dict[str, dict[str, int]]
    queued: set[tuple[str, str]]


def production(state: dict, feature: str, known: list[dict]) -> Production:
    """Stocks des trois ateliers. Dans ces dictionnaires, le jeu omet les articles à zéro."""
    planets = checked_planets(state)
    actual = {p["name"]: p["spatialLocation"]["address"] for p in planets}
    if known and (len(known) != len(actual) or {p.get("name") for p in known} != actual.keys()
                  or any(p.get("coords") and p["coords"] != actual[p["name"]] for p in known)):
        raise GameUiError("planètes du chantier différentes du scan")
    if feature == "ships":
        field, category, ids = "ships", "ship", model_names(planets)
        if not ids:
            raise GameUiError("catalogue des vaisseaux absent")
    elif feature == "devices":
        field, category, ids = "specialUnits", "special", DEVICE_IDS
    elif feature == "components":
        field, category, ids = "components", "component", PART_IDS
    else:
        raise GameUiError("atelier inconnu")
    counts: dict[str, dict[str, int]] = {}
    queued: set[tuple[str, str]] = set()
    for p in planets:
        values = p.get(field)
        if not isinstance(values, dict) or any(not integer(values.get(key, 0)) for key in ids):
            raise GameUiError("effectifs du chantier absents ou illisibles")
        counts[p["name"]] = {label: int(values.get(key, 0)) for key, label in ids.items()}
        for line in queue_lines(p):
            key = line.get("id")
            if isinstance(key, str) and key in ids and line["type"] in (category, "yard"):
                queued.add((p["name"], ids[key]))
    return Production(counts, queued)

"""Fonderie (événement « Fonderies Khar'Zul ») : réglages, lectures de texte et suivi de l'envoi programmé.

Relevé du vrai jeu (Kael, 2026-12-08, lecture seule) : une attaque groupée sur la Fonderie d'une alliance apparaît dans
Opérations › « Missions en cours » (carte « Attaque groupée » : cible « Fonderie de <alliance> », adresse, heure d'engagement
avec son compte à rebours). Les recycleurs partent par Opérations › Flotte › Recyclage (« Recycleur I », « Recycleur II »).
Ce module ne touche pas au jeu : il valide les réglages, lit les textes et garde l'état dans `foundry.json`.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path

FILE_NAME = "foundry.json"
UNITS = ("Recycleur I", "Recycleur II")
MAX_DELAY_SECONDS = 3600
MAX_COUNT = 1_000_000
DEFAULT_SETTINGS: dict = {"delay_s": 30, "target": ""}
EMPTY_STATE: dict = {"operation": None, "scan": None, "selection": {}, "armed": None, "result": None}
CLOCK_TOLERANCE_SECONDS = 3.0  # écart toléré entre l'heure ISO du jeu et le compte à rebours affiché

_ADDRESS_RE = re.compile(r"[A-Z]\d{2} \d{2} \d{2}")
_COMPACT_RE = re.compile(r"^([A-Z]\d{2})(\d{2})(\d{2})$")
_COUNTDOWN_RE = re.compile(r"^(?:(\d+):)?(\d{1,3}):(\d{2})$")


class FoundryError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def normalize_address(text: str | None) -> str | None:
    """« b185583 » ou « B18 55 83 » → « B18 55 83 » ; None si ce n'est pas une adresse du jeu."""
    compact = re.sub(r"\s+", "", text or "").upper()
    found = _COMPACT_RE.match(compact)
    return " ".join(found.groups()) if found else None


def validate(data) -> dict:
    """Réglages complets et valides : délai d'arrivée après l'impact (secondes) et coordonnées de la cible saisies par le joueur
    (la Fonderie change de place à chaque événement ; vide : pas encore saisies)."""
    if not isinstance(data, dict):
        raise FoundryError(["Réglages de la Fonderie illisibles."])
    merged = {**DEFAULT_SETTINGS, **data}
    delay, target = merged["delay_s"], merged["target"]
    errors: list[str] = []
    if not isinstance(delay, int) or isinstance(delay, bool) or not 0 <= delay <= MAX_DELAY_SECONDS:
        errors.append(f"Délai après l'impact : un entier de 0 à {MAX_DELAY_SECONDS} secondes.")
    if not isinstance(target, str) or (target.strip() and normalize_address(target) is None):
        errors.append("Coordonnées de la cible : au format B18 55 83.")
    if errors:
        raise FoundryError(errors)
    return {"delay_s": delay, "target": normalize_address(target) or ""}


def parse_address(text: str) -> str | None:
    """« B18 55 83 » (ou un texte qui la contient) → l'adresse ; None sinon."""
    found = _ADDRESS_RE.search(text or "")
    return found.group(0) if found else None


def is_foundry(target: str) -> bool:
    return "fonderie" in (target or "").casefold()


def parse_countdown(text: str | None) -> int | None:
    """Compte à rebours du jeu : « 84:36 » (minutes:secondes) ou « 01:12:34 » (heures:minutes:secondes) → secondes."""
    found = _COUNTDOWN_RE.match((text or "").strip())
    if not found:
        return None
    hours, minutes, seconds = found.groups()
    if hours is None:
        return int(minutes) * 60 + int(seconds)
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds)


def _iso_epoch(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat((iso or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def engagement_epoch(iso: str | None, countdown: str | None, read_at: float) -> tuple[float | None, str]:
    """Instant de l'engagement (l'impact) en secondes epoch, et une note si les deux lectures se contredisent.

    L'heure ISO donne la milliseconde ; le compte à rebours est calculé par le jeu avec l'horloge du serveur. S'ils s'accordent à
    quelques secondes près, on prend l'heure ISO ; sinon (horloge du conteneur décalée) on se fie au compte à rebours."""
    exact, remaining = _iso_epoch(iso), parse_countdown(countdown)
    by_countdown = read_at + remaining if remaining is not None else None
    if exact is None:
        return by_countdown, ""
    if by_countdown is None or abs(exact - by_countdown) <= CLOCK_TOLERANCE_SECONDS:
        return exact, ""
    return by_countdown, f"horloge décalée de {exact - by_countdown:+.0f} s : compte à rebours du jeu retenu"


def build_operation(raw: dict, read_at: float) -> dict | None:
    """Carte « Attaque groupée » lue dans la page (voir `OPERATIONS_JS`) → opération suivie ; None si cible ou heure illisibles."""
    address = parse_address(raw.get("address", ""))
    at, note = engagement_epoch(raw.get("iso"), raw.get("countdown"), read_at)
    if not address or at is None:
        return None
    return {"target": str(raw.get("target", "")).strip(), "address": address, "engagement_at": at, "read_at": read_at,
            "resolving": bool(raw.get("resolving")), "note": note}


def pick_foundry(operations: list[dict], now: float) -> tuple[dict | None, int]:
    """La Fonderie à traiter parmi les opérations lues : la prochaine à s'engager (une opération déjà engagée est écartée).
    Renvoie aussi le nombre d'attaques groupées sur une Fonderie trouvées (pour le dire au joueur)."""
    foundries = [op for op in operations if is_foundry(op["target"])]
    coming = sorted((op for op in foundries if op["engagement_at"] > now and not op["resolving"]), key=lambda op: op["engagement_at"])
    return (coming[0] if coming else None), len(foundries)


def clean_counts(raw) -> dict[str, int]:
    """{unité: nombre} limité aux deux recycleurs, entiers de 1 à MAX_COUNT (le reste est ignoré)."""
    out: dict[str, int] = {}
    for unit in UNITS:
        value = raw.get(unit) if isinstance(raw, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_COUNT:
            out[unit] = value
    return out


def clamp_to_stock(counts: dict[str, int], stock: dict[str, int]) -> dict[str, int]:
    """Ce qui peut vraiment partir : jamais plus que le stock lu sur la planète."""
    return {u: min(n, stock.get(u, 0)) for u, n in counts.items() if min(n, stock.get(u, 0)) > 0}


def scan_planets_sentence(planets: list[dict]) -> str:
    return ", ".join(f"{p['name']} ({p['stocks'].get('Recycleur I', 0)} I, {p['stocks'].get('Recycleur II', 0)} II)" for p in planets)


class FoundryStore:
    """Réglages, opération reconnue, relevé des recycleurs, sélection, envoi programmé et dernier résultat (`foundry.json`)."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._settings = copy.deepcopy(DEFAULT_SETTINGS)
        self._state = copy.deepcopy(EMPTY_STATE)
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf8"))  # type: ignore[union-attr]
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        try:
            self._settings = validate(saved.get("settings") or {})
        except FoundryError:
            pass
        if isinstance(saved.get("state"), dict):
            self._state = {**copy.deepcopy(EMPTY_STATE), **saved["state"]}

    def _save(self) -> None:
        if self._path is None:
            return
        payload = json.dumps({"settings": self._settings, "state": self._state}, ensure_ascii=False, indent=1)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf8") as handle:
                handle.write(payload)
            os.replace(tmp, self._path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    @property
    def persistent(self) -> bool:
        return self._path is not None

    def get(self) -> dict:
        return copy.deepcopy(self._settings)

    def replace(self, data) -> dict:
        self._settings = validate(data)
        self._save()
        return self.get()

    def state(self) -> dict:
        return copy.deepcopy(self._state)

    def set_state(self, **values) -> dict:
        self._state = {**self._state, **copy.deepcopy(values)}
        self._save()
        return self.state()

    def set_selection(self, selection) -> dict:
        """Sélection du joueur {planète: {unité: nombre}} : seules les planètes du dernier relevé, et seulement les nombres valides."""
        known = {p["name"] for p in (self._state["scan"] or {}).get("planets", [])}
        cleaned = {name: counts for name, raw in (selection or {}).items()
                   if name in known and (counts := clean_counts(raw))}
        self.set_state(selection=cleaned)
        return cleaned

    def arm(self, operation: dict, planets: list[dict], settings: dict, now: float | None = None) -> dict:
        """Programme l'envoi : arrivée voulue = impact + délai du joueur ; chaque planète porte son trajet et son heure de départ
        (arrivée − trajet, vide tant que le trajet est inconnu)."""
        armed = {"operation": operation, "delay_s": settings["delay_s"], "target": settings["target"],
                 "arrive_at": operation["engagement_at"] + settings["delay_s"], "planets": planets,
                 "armed_at": now if now is not None else time.time()}
        self.set_state(armed=armed)
        return armed


def depart_time(arrive_at: float, travel_s: float | None) -> float | None:
    """Heure de départ qui fait arriver la flotte à `arrive_at` ; None si le trajet est inconnu."""
    return arrive_at - travel_s if travel_s else None


def plan_sentence(planets: list[dict], arrive_at: float, clock) -> str:
    """Le plan en une phrase (« K64-Ker part à 19:55:20, … ») ; `clock` met un instant en heure française."""
    parts = []
    for p in planets:
        if p.get("status"):
            parts.append(f"{p['name']} : {p.get('note') or p['status']}")
        elif p.get("depart_at"):
            parts.append(f"{p['name']} part à {clock(p['depart_at'])} (trajet {int(p['travel_s'] // 60)} min {int(p['travel_s'] % 60)} s)")
        else:
            parts.append(f"{p['name']} : trajet connu seulement après l'impact")
    return f"Arrivée voulue à {clock(arrive_at)}. " + " ; ".join(parts) + "."

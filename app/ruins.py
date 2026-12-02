"""Recyclage des ruines (événement « Ruée de Ruines ») : réglages, suivi de la vague en cours et lecture des textes du jeu.

Relevé sur le vrai jeu (2026-12-02, Asterion et Kael) :
  - pop-up « Nouvelle vague détectée » (titre « Ruée de ruines », croix « Fermer l’alerte », boutons « Plus tard » et
    « Ouvrir la galaxie ») avec « Champs de ruines apparus : 12 », « Début de vague », « Fin de vague au plus tard » ;
  - fiche d'une ruine : « Champ de ruines événementiel », « Expire dans 57:47 », « Maximum : 4 recycleurs » ;
  - Missions › Événements › Ruée de Ruines › « Apparitions » : ruines par vague, cadence, plafond de recycleurs par mission,
    durée d'affichage (propres à chaque univers) ;
  - mission « Recyclage » par la Flotte : lignes « Recycleur I » (« Stock : N », champ « Quantité Recycleur I », bouton « Max »),
    « Temps de trajet », « Heure d'arrivée », bouton « LANCER LA FLOTTE ».

Fichier `<data_dir>/ruins.json` : {"settings": {...}, "state": {...}}.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import time
from pathlib import Path

FILE_NAME = "ruins.json"
UNITS = {"I": "Recycleur I", "II": "Recycleur II"}
MAX_COUNT = 100_000
MAX_MARGIN_SECONDS = 3600
MAX_CADENCE_MINUTES = 24 * 60
PENDING_MAX_AGE = 90 * 60  # une ruine s'affiche 30 à 60 min : au-delà, la vague signalée est considérée comme expirée
MAX_CHECK_MINUTES = 240
HANDLED_TTL = 3 * 3600  # une ruine déjà traitée n'est pas reprise pendant ce délai (elles ne durent qu'une heure au plus)
DEFAULT_SETTINGS: dict = {"unit": "I", "mode": "count", "count": 4, "margin_s": 120, "check_every": 10,
                          "cadence_auto": True, "cadence_min": None, "cadence_max": None}
EMPTY_STATE: dict = {"pending": None, "wave": None, "last_wave": None, "last_wave_at": None, "handled": {}, "event_over_until": None,
                     "rules": None, "rules_day": ""}


class RuinError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def _int_in(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def validate(data) -> dict:
    """Réglages complets et valides : Recycleur I ou II, un nombre ou « Max » (bouton du jeu), marge d'arrivée, cadence."""
    if not isinstance(data, dict):
        raise RuinError(["Réglages de recyclage illisibles."])
    merged = {**DEFAULT_SETTINGS, **data}
    errors: list[str] = []
    if merged["unit"] not in UNITS:
        errors.append("Vaisseau : Recycleur I ou Recycleur II.")
    if merged["mode"] not in ("count", "max"):
        errors.append("Quantité : un nombre ou « Max ».")
    if not _int_in(merged["count"], 1, MAX_COUNT):
        errors.append(f"Nombre de recycleurs : un entier de 1 à {MAX_COUNT}.")
    if not _int_in(merged["margin_s"], 0, MAX_MARGIN_SECONDS):
        errors.append(f"Marge avant l'expiration : de 0 à {MAX_MARGIN_SECONDS} secondes.")
    if not _int_in(merged["check_every"], 1, MAX_CHECK_MINUTES):
        errors.append(f"Vérification : toutes les 1 à {MAX_CHECK_MINUTES} minutes.")
    if not isinstance(merged["cadence_auto"], bool):
        errors.append("Cadence automatique : oui ou non.")
    low, high = merged["cadence_min"], merged["cadence_max"]
    for name, value in (("minimum", low), ("maximum", high)):
        if value is not None and not _int_in(value, 1, MAX_CADENCE_MINUTES):
            errors.append(f"Cadence : le {name} doit être entre 1 et {MAX_CADENCE_MINUTES} minutes.")
    if not errors and low is not None and high is not None and low > high:
        errors.append("Cadence : le minimum dépasse le maximum.")
    if errors:
        raise RuinError(errors)
    return {key: merged[key] for key in DEFAULT_SETTINGS}


class RuinStore:
    """Réglages et suivi de la vague (signalée, ruines trouvées, envois faits), gardés dans `ruins.json`."""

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
        except RuinError:
            pass
        if isinstance(saved.get("state"), dict):
            self._state = {**copy.deepcopy(EMPTY_STATE), **saved["state"]}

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

    def signal_wave(self, source: str, count: int | None = None, now: float | None = None) -> dict:
        """Une vague vient d'être signalée (pop-up, bouton ou Discord) : elle devient la vague à traiter."""
        pending = {"at": now if now is not None else time.time(), "source": source, "count": count}
        self.set_state(pending=pending, wave=None, last_wave_at=pending["at"])  # la vague sert de repère à la fenêtre suivante
        return pending

    def mark_handled(self, addresses: list[str], now: float | None = None) -> None:
        """Ruines traitées (ou abandonnées) : une vérification ultérieure ne les prend pas pour une nouvelle vague."""
        now = now if now is not None else time.time()
        kept = {a: t for a, t in self._state["handled"].items() if now - t < HANDLED_TTL}
        self.set_state(handled={**kept, **{a: now for a in addresses}})

    def fresh(self, addresses: list[str], now: float | None = None) -> list[str]:
        """Les ruines de la liste qui n'ont pas déjà été traitées récemment."""
        now = now if now is not None else time.time()
        done = self._state["handled"]
        return [a for a in addresses if a not in done or now - done[a] >= HANDLED_TTL]

    def _save(self) -> None:
        if not self._path:
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".ruins-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"settings": self._settings, "state": self._state}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            pass  # l'enregistrement est facultatif : le bot continue en mémoire


# ------------------------------------------------------------------------------ lecture des textes du jeu
_COUNT_RE = re.compile(r"Champs? de ruines apparus?\s*:?\s*(\d+)", re.I)
_EXPIRE_RE = re.compile(r"Expire dans\s+(?:(\d+):)?(\d{1,2}):(\d{2})", re.I)
_MAXIMUM_RE = re.compile(r"Maximum\s*:\s*(\d+)\s*recycleurs?", re.I)
_RANGE = r"(\d+)\s*[–\-]\s*(\d+)\s*min"
_CADENCE_RE = re.compile(r"Cadence\s*:?\s*" + _RANGE, re.I)
_DISPLAY_RE = re.compile(r"Durée d['’]affichage\s*:?\s*" + _RANGE, re.I)
_CEILING_RE = re.compile(r"Plafond\s*:?\s*(\d+)\s*recycleurs?", re.I)
_PER_WAVE_RE = re.compile(r"Ruines par vague\s*:?\s*(\d+)", re.I)
_TRAVEL_RE = re.compile(r"(\d+)\s*(j|h|min|m|s)\b", re.I)
_TRAVEL_UNITS = {"j": 86400, "h": 3600, "min": 60, "m": 60, "s": 1}
_ADDRESS_RE = re.compile(r"\b([A-Z]\d{2} \d{2} \d{2})\b")


def is_wave_popup(text: str) -> bool:
    return "nouvelle vague détectée" in (text or "").lower()


def parse_popup(text: str) -> dict:
    """Pop-up « Nouvelle vague détectée » : nombre de champs de ruines annoncé (None s'il est illisible)."""
    found = _COUNT_RE.search(text or "")
    return {"count": int(found.group(1)) if found else None}


def parse_expire(text: str) -> int | None:
    """« Expire dans 57:47 » → 3467 secondes ; « Expire dans 1:02:10 » → heures:minutes:secondes. None si illisible."""
    found = _EXPIRE_RE.search(text or "")
    if not found:
        return None
    hours, minutes, seconds = (int(found.group(1) or 0), int(found.group(2)), int(found.group(3)))
    return hours * 3600 + minutes * 60 + seconds


def parse_maximum(text: str) -> int | None:
    """« Maximum : 4 recycleurs » → 4."""
    found = _MAXIMUM_RE.search(text or "")
    return int(found.group(1)) if found else None


def parse_travel(text: str) -> int | None:
    """« 41 min 55 s » → 2515 ; « 1 h 16 min 56 s » → 4616. None si rien n'est lisible (tiret « — »)."""
    parts = _TRAVEL_RE.findall(text or "")
    if not parts:
        return None
    return sum(int(n) * _TRAVEL_UNITS[u.lower()] for n, u in parts)


def parse_rules(text: str) -> dict:
    """Fenêtre « Apparitions » de l'événement : ruines par vague, cadence, plafond de recycleurs, durée d'affichage."""
    rules: dict = {}
    if found := _PER_WAVE_RE.search(text or ""):
        rules["per_wave"] = int(found.group(1))
    if found := _CADENCE_RE.search(text or ""):
        rules["cadence_min"], rules["cadence_max"] = int(found.group(1)), int(found.group(2))
    if found := _CEILING_RE.search(text or ""):
        rules["ceiling"] = int(found.group(1))
    if found := _DISPLAY_RE.search(text or ""):
        rules["display_min"], rules["display_max"] = int(found.group(1)), int(found.group(2))
    return rules


def parse_address(text: str) -> str | None:
    found = _ADDRESS_RE.search(text or "")
    return found.group(1) if found else None


# ------------------------------------------------------------------------------ décisions
def cap_quantity(wanted: int, stock: int, maximum: int | None, ceiling: int | None) -> int:
    """Nombre de recycleurs réellement envoyés : jamais plus que le stock, le maximum de la ruine ni le plafond de l'événement."""
    limits = [wanted, stock] + [v for v in (maximum, ceiling) if v is not None]
    return max(0, min(limits))


def arrives_in_time(travel_s: int | None, expire_s: int | None, margin_s: int) -> bool | None:
    """La flotte arrive-t-elle avant l'expiration, marge comprise ? None : l'une des durées est illisible."""
    if travel_s is None or expire_s is None:
        return None
    return travel_s + margin_s <= expire_s


def expected_window(settings: dict, rules: dict | None, last_wave_at: float | None) -> tuple[float, float] | None:
    """Fenêtre (début, fin) dans laquelle la prochaine vague est attendue : dernière vague + cadence. None : inconnue."""
    low, high = settings.get("cadence_min"), settings.get("cadence_max")
    if settings.get("cadence_auto") and rules and rules.get("cadence_min"):
        low, high = rules["cadence_min"], rules["cadence_max"]
    if last_wave_at is None or low is None or high is None:
        return None
    return last_wave_at + low * 60, last_wave_at + high * 60


def _skip_reason(has_stock: bool) -> str:
    return "trop loin : arriverait après l'expiration" if has_stock else "plus de recycleurs disponibles"


def assign_planets(ruins: list[str], stocks: dict[str, int], travel: dict[tuple[str, str], int | None],
                   want: dict[str, int | None], expire: dict[str, int | None], margin_s: int) -> tuple[dict, dict]:
    """Planète la plus proche (trajet le plus court) pour chaque ruine, ruines les plus pressées d'abord.

    Une planète n'est retenue que si elle a encore des recycleurs et si la flotte arrive avant l'expiration (trajet illisible :
    retenue en dernier recours). `want[ruine]` : nombre voulu (None : tout le stock restant). Renvoie
    ({ruine: (planète, quantité)}, {ruine: raison}).
    """
    left = {planet: n for planet, n in stocks.items() if n > 0}
    plan: dict[str, tuple[str, int]] = {}
    skipped: dict[str, str] = {}
    for address in sorted(ruins, key=lambda a: (expire.get(a) is None, expire.get(a) or 0)):
        options = []
        for planet, n in left.items():
            seconds = travel.get((planet, address))
            if n > 0 and arrives_in_time(seconds, expire.get(address), margin_s) is not False:
                options.append((float("inf") if seconds is None else seconds, planet))
        if not options:
            skipped[address] = _skip_reason(any(n > 0 for n in left.values()))
            continue
        planet = min(options)[1]
        wanted = want.get(address)
        quantity = left[planet] if not wanted else min(wanted, left[planet])
        left[planet] -= quantity
        plan[address] = (planet, quantity)
    return plan, skipped


def check_allowed(settings: dict, rules: dict | None, last_wave_at: float | None, now: float) -> bool:
    """Le bot doit-il chercher des ruines maintenant ? Oui dans la fenêtre de la prochaine vague, et aussi après elle (vague
    manquée) ; oui tout le temps tant que la dernière vague (ou la cadence) est inconnue ; non avant le début de la fenêtre."""
    window = expected_window(settings, rules, last_wave_at)
    return window is None or now >= window[0]


def next_check_at(settings: dict, rules: dict | None, last_wave_at: float | None, now: float) -> float:
    """Heure de la prochaine vérification : le début de la fenêtre si elle n'a pas commencé, sinon dans `check_every` minutes."""
    window = expected_window(settings, rules, last_wave_at)
    if window is not None and now < window[0]:
        return window[0]
    return now + settings["check_every"] * 60

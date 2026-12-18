"""Scan des Errants : réglage de l'heure du jour, relevé (nom, faction, points, positions) et classement.

Relevé sur le vrai jeu (2026-12-02, Asterion) : Galaxie › onglet « Secteurs », filtre « Planètes Errants » : une ligne par planète
(« Nom [AI] », « Planète · Adresse », avatar dont le nom commence par la faction) ; un clic sur la ligne « Planète · Adresse » ouvre
« Planète sélectionnée » avec « Points du joueur ». Les points sont ceux du joueur : un Errant a la même valeur sur toutes ses planètes.

Fichier `<data_dir>/errants.json` : {"settings": {"time": "HH:MM" ou ""}, "state": {"last_auto_day": ""}, "result": {...},
"geometry": {...}, "last_status": {...}} (la place des secteurs sur la carte, voir errant_geo.py ; absente tant que le calibrage n'a pas réussi ; `last_status` : la ligne
d'état du dernier scan fini, gardée pour qu'un redémarrage n'efface plus « Dernier scan … », GRAZI-296).
Le scan ne tourne jamais en boucle : à la demande, ou une fois par jour à l'heure choisie (heure française).
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import traceback
from datetime import datetime
from pathlib import Path

from .errant_geo import Geometry, group_by_planet
from .planning import TIMEZONE, local_date
from .spying import FACTIONS

FILE_NAME = "errants.json"
CATCH_UP_MINUTES = 60  # après un redémarrage ou un jeu indisponible, le scan du jour part encore dans l'heure qui suit l'heure choisie
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
ROW_RE = re.compile(r"^(?P<planet>.*?)\s*·\s*(?P<address>[A-Z]\d{2} \d{2} \d{2})$")
DEFAULT_SETTINGS: dict = {"time": ""}
EMPTY_RESULT: dict = {"scanned_at": None, "source": "", "complete": False, "errants": []}
EMPTY_STATE: dict = {"last_auto_day": ""}
MAX_STATUS_TEXT = 300  # une ligne d'état n'a pas à être plus longue ; borne un fichier modifié à la main


def clean_status(raw) -> dict:
    """Ligne d'état relue du fichier : seulement des textes courts, des nombres et des cases à cocher (le reste est ignoré)."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for key, value in raw.items():
        if not isinstance(key, str) or key == "running":
            continue
        if isinstance(value, (bool, int, float)):
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:MAX_STATUS_TEXT]
    return out


def describe_error(exc: BaseException) -> str:
    """Erreur lisible pour le journal : son type, la dernière fonction du bot par où elle est passée et la première ligne de son
    message (GRAZI-196 : « erreur (Error) » seul ne disait rien). Les messages du navigateur ne citent que des éléments de page."""
    ours = [f for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).parent == Path(__file__).parent]
    where = f" dans {ours[-1].name} (ligne {ours[-1].lineno})" if ours else ""
    lines = str(exc).strip().splitlines()
    return f"{type(exc).__name__}{where} : {lines[0][:200] if lines else 'sans message'}"


class ErrantError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def validate(data) -> dict:
    """Réglages : seulement l'heure et la minute du scan quotidien (vide : pas de scan planifié)."""
    if not isinstance(data, dict):
        raise ErrantError(["Réglages du scan des Errants illisibles."])
    value = data.get("time", "")
    if value is None:
        value = ""
    if not isinstance(value, str) or (value.strip() and not TIME_RE.match(value.strip())):
        raise ErrantError(["Heure du scan : au format HH:MM (de 00:00 à 23:59), ou vide pour ne pas planifier."])
    return {"time": value.strip()}


def parse_name(text: str) -> str:
    """« Dorn-Forge-152 [AI] » → « Dorn-Forge-152 » (vide si ce n'est pas un Errant)."""
    cleaned = " ".join((text or "").split())
    return cleaned[: -len("[AI]")].strip() if cleaned.endswith("[AI]") else ""


def parse_planet_line(text: str) -> tuple[str, str] | None:
    """« Dorn-Forge-152 7 · I27 62 39 » → (« Dorn-Forge-152 7 », « I27 62 39 »)."""
    match = ROW_RE.match(" ".join((text or "").split()))
    return (match["planet"], match["address"]) if match else None


def parse_points(text: str | None) -> int | None:
    """« 981 686 996 » (espaces fines ou insécables) → 981686996 ; None si ce n'est pas un nombre."""
    digits = re.sub(r"[\s.,]", "", text or "")
    return int(digits) if digits.isdigit() else None


def parse_row(name_text: str, line_text: str, faction: str) -> dict | None:
    """Une ligne de la liste : {name, planet, address, faction}, ou None si ce n'est pas la planète d'un Errant."""
    name, line = parse_name(name_text), parse_planet_line(line_text)
    if not name or line is None:
        return None
    return {"name": name, "planet": line[0], "address": line[1], "faction": faction if faction in FACTIONS else ""}


def add_row(errants: dict[str, dict], row: dict) -> None:
    """Ajoute la planète à son Errant (créé au besoin) ; une même adresse n'est jamais comptée deux fois."""
    entry = errants.setdefault(row["name"], {"name": row["name"], "faction": row["faction"], "points": None, "planets": []})
    if not entry["faction"] and row["faction"]:
        entry["faction"] = row["faction"]
    if all(p["address"] != row["address"] for p in entry["planets"]):
        entry["planets"].append({"planet": row["planet"], "address": row["address"]})


def ranked(errants: list[dict]) -> list[dict]:
    """Classement par points décroissants (points inconnus en dernier, puis par nom), avec le rang et les positions triées."""
    ordered = sorted(errants, key=lambda e: (e["points"] is None, -(e["points"] or 0), e["name"].lower()))
    return [{**e, "rank": i, "planets": sorted(e["planets"], key=lambda p: p["address"])} for i, e in enumerate(ordered, start=1)]


def _now() -> datetime:
    return datetime.now(TIMEZONE)


class ErrantStore:
    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._settings = copy.deepcopy(DEFAULT_SETTINGS)
        self._state = copy.deepcopy(EMPTY_STATE)
        self._result = copy.deepcopy(EMPTY_RESULT)
        self._geometry: Geometry | None = None
        self._last_status: dict = {}
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf8"))
            self._settings = validate(raw.get("settings", {}))
            self._state = {"last_auto_day": str((raw.get("state") or {}).get("last_auto_day") or "")}
            result = raw.get("result") or {}
            self._result = {**EMPTY_RESULT, **{k: result[k] for k in EMPTY_RESULT if k in result}}
            self._geometry = Geometry.from_dict(raw.get("geometry"))
            self._last_status = clean_status(raw.get("last_status"))
        except (OSError, ValueError, ErrantError, AttributeError):
            pass  # absent ou illisible : valeurs par défaut

    @property
    def persistent(self) -> bool:
        return self._path is not None

    def settings(self) -> dict:
        return copy.deepcopy(self._settings)

    def result(self) -> dict:
        """Dernier relevé, déjà classé."""
        out = copy.deepcopy(self._result)
        out["errants"] = ranked(out["errants"])
        out["planet_count"] = sum(len(e["planets"]) for e in out["errants"])
        out["factions"] = {f: sum(1 for e in out["errants"] if e["faction"] == f) for f in FACTIONS}
        return out

    def geometry(self) -> Geometry | None:
        return self._geometry

    def save_geometry(self, geometry: Geometry) -> None:
        self._geometry = geometry
        self._write()

    def groups(self, mine: list[dict]) -> dict:
        """Errants rangés sous la planète du joueur la plus proche (une ligne par planète d'Errant)."""
        return group_by_planet(self.result()["errants"], mine, self._geometry)

    def replace_settings(self, data) -> dict:
        self._settings = validate(data)
        # Une heure déjà passée aujourd'hui vaut pour demain : enregistrer à 14:10 un scan « 14:00 » ne le lance pas sur-le-champ.
        self._state["last_auto_day"] = local_date() if self._passed_today() else ""
        self._write()
        return self.settings()

    def last_status(self) -> dict:
        """Ligne d'état du dernier scan fini (vide si aucun) : elle reste affichée après un redémarrage, jusqu'au scan suivant."""
        return copy.deepcopy(self._last_status)

    def save_status(self, status: dict) -> None:
        self._last_status = clean_status(status)
        self._write()

    def save_result(self, errants: list[dict], source: str, complete: bool) -> None:
        self._result = {"scanned_at": _now().strftime("%Y-%m-%d %H:%M:%S"), "source": source, "complete": complete,
                        "errants": copy.deepcopy(errants)}
        self._write()

    # ------------------------------------------------------------------ scan quotidien
    def _minutes(self) -> int | None:
        match = TIME_RE.match(self._settings["time"])
        return int(match[1]) * 60 + int(match[2]) if match else None

    def _passed_today(self) -> bool:
        wanted = self._minutes()
        now = _now()
        return wanted is not None and now.hour * 60 + now.minute >= wanted

    def auto_due(self) -> bool:
        """Vrai dans l'heure qui suit l'heure choisie, tant que le scan automatique du jour n'a pas été entrepris."""
        wanted = self._minutes()
        if wanted is None or self._state["last_auto_day"] == local_date():
            return False
        now = _now()
        late = now.hour * 60 + now.minute - wanted
        return 0 <= late < CATCH_UP_MINUTES

    def mark_auto_done(self) -> None:
        """Le scan du jour est entrepris (réussi ou non) : il ne repart pas avant demain, jamais en boucle."""
        self._state["last_auto_day"] = local_date()
        self._write()

    def next_auto(self) -> str:
        """Prochain scan automatique : « aujourd'hui à 14:00 », « demain à 14:00 », ou vide."""
        wanted = self._settings["time"]
        if not wanted:
            return ""
        today_pending = self._state["last_auto_day"] != local_date() and not self._passed_today()
        return f"aujourd'hui à {wanted}" if today_pending or self.auto_due() else f"demain à {wanted}"

    def _write(self) -> None:
        if not self._path:
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".errants-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"settings": self._settings, "state": self._state, "result": self._result,
                           "geometry": self._geometry.to_dict() if self._geometry else None,
                           "last_status": self._last_status}, f, ensure_ascii=False)
            os.replace(tmp, self._path)
        except OSError:
            pass  # l'enregistrement est facultatif : le bot continue en mémoire

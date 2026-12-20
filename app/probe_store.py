"""Sondage automatique des Errants classés : réglages, planètes déjà sondées, séances effectuées (GRAZI-166).

Fichier `<data_dir>/errant_probes.json` : {"settings": {...}, "records": {adresse: {...}}, "sessions": [...]}.
  - réglages : planète de départ, nombre de cibles, moyen (Pilier = Drone, ou Sonde), minimum par ressource (0 = ressource ignorée),
    délai (en heures) pendant lequel une planète déjà sondée n'est pas sondée de nouveau, factions, « les plus proches d'abord » ;
  - `records` : pour chaque planète d'Errant tentée, le dernier résultat (rapport lu, ou raison de l'échec) et l'heure ;
  - `sessions` : les dernières séances (heure, planète, moyen, cibles sondées, retenues).
Le bot ne sonde jamais deux fois la même planète dans le délai choisi, sauf case « Reprendre aussi les cibles déjà sondées ».
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from .planning import TIMEZONE
from .spying import FACTIONS, MAX_AMOUNT, RESOURCES

FILE_NAME = "errant_probes.json"
METHODS = {"pilier": "Pilier (Drone)", "sonde": "Sonde"}
MAX_COUNT = 2000
MAX_DELAY_HOURS = 24 * 30
MAX_SESSIONS = 30
STAMP = "%Y-%m-%d %H:%M:%S"
# Statuts d'une planète tentée : « done » = rapport lu ; les autres = refus du jeu (ou rapport chiffré, GRAZI-203), propres au moyen utilisé.
DONE, OUT_OF_RANGE, CLOSED, REFUSED, ENCRYPTED = "done", "out_of_range", "closed", "refused", "encrypted"
DEFAULT_SETTINGS: dict = {"planet": "", "count": 50, "method": "pilier", "minimums": {r: 0 for r in RESOURCES}, "delay_hours": 24,
                          "factions": list(FACTIONS),  # GRAZI-183 : toutes les factions cochées par défaut (comportement d'avant)
                          "nearest_first": False}  # GRAZI-203 : faux = ordre du classement (comportement d'avant)


class ProbeError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def _whole(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def validate(data, known_planets: list[str] | None = None) -> dict:
    if not isinstance(data, dict):
        raise ProbeError(["Réglages du sondage illisibles."])
    out, errors = copy.deepcopy(DEFAULT_SETTINGS), []
    planet = data.get("planet", "")
    if not isinstance(planet, str):
        errors.append("Planète de départ : un nom.")
    else:
        out["planet"] = planet.strip()
        if out["planet"] and known_planets and out["planet"] not in known_planets:
            errors.append(f"Planète inconnue : {out['planet']} (relancez le scan des planètes).")
    if not _whole(data.get("count", out["count"]), 1, MAX_COUNT):
        errors.append(f"Nombre de cibles : un entier de 1 à {MAX_COUNT}.")
    else:
        out["count"] = data.get("count", out["count"])
    if data.get("method", out["method"]) not in METHODS:
        errors.append("Moyen : Pilier (Drone) ou Sonde.")
    else:
        out["method"] = data.get("method", out["method"])
    if not _whole(data.get("delay_hours", out["delay_hours"]), 1, MAX_DELAY_HOURS):
        errors.append(f"Délai : un nombre entier d'heures, de 1 à {MAX_DELAY_HOURS}.")
    else:
        out["delay_hours"] = data.get("delay_hours", out["delay_hours"])
    minimums = data.get("minimums", {})
    if not isinstance(minimums, dict):
        errors.append("Minimums : un nombre par ressource.")
    else:
        for r in RESOURCES:
            if not _whole(minimums.get(r, 0), 0, MAX_AMOUNT):
                errors.append(f"Minimum de {r} : un nombre entier positif (0 = ressource ignorée).")
            else:
                out["minimums"][r] = minimums.get(r, 0)
    _check_factions(data, out, errors)
    nearest = data.get("nearest_first", out["nearest_first"])
    if not isinstance(nearest, bool):
        errors.append("Les plus proches d'abord : coché ou non.")
    else:
        out["nearest_first"] = nearest
    if errors:
        raise ProbeError(errors)
    return out


def _check_factions(data: dict, out: dict, errors: list[str]) -> None:
    """Factions d'Errants à sonder : au moins une ; toutes si le fichier n'en dit rien (anciens fichiers)."""
    factions = data.get("factions", list(FACTIONS))
    if not isinstance(factions, list) or any(f not in FACTIONS for f in factions):
        errors.append(f"Factions : parmi {', '.join(FACTIONS.values())}.")
    elif not factions:
        errors.append("Factions : cochez au moins une faction à sonder.")
    else:
        out["factions"] = [f for f in FACTIONS if f in factions]  # ordre fixe, sans doublon


def exceeds(resources: dict, minimums: dict) -> bool:
    """Vrai si AU MOINS UNE ressource réglée (minimum supérieur à 0) atteint son minimum."""
    return any(minimums[r] > 0 and (resources.get(r) or 0) >= minimums[r] for r in RESOURCES)


def _now() -> datetime:
    return datetime.now(TIMEZONE)


def _age_hours(stamp: str, now: datetime) -> float | None:
    try:
        return (now - datetime.strptime(stamp, STAMP).replace(tzinfo=TIMEZONE)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def is_fresh(record: dict | None, method: str, delay_hours: int, now: datetime, reuse: bool = False) -> bool:
    """Vrai si ce résultat empêche de retenter la planète : sondée depuis moins de `delay_hours` (sauf `reuse`), ou refus récent du
    jeu pour le même moyen (inutile de redemander à chaque séance)."""
    if not record or record.get("forgotten"):  # « Vider la mémoire » (GRAZI-264) : la planète redevient sondable
        return False
    age = _age_hours(record.get("at", ""), now)
    if age is None or age >= delay_hours:
        return False
    if record["status"] == DONE:
        return not reuse
    return record.get("method") == method


def wanted_faction(entry: dict, factions: list[str] | None) -> bool:
    """Vrai si l'Errant est d'une faction cochée. Toutes cochées : aucun filtre. Sinon une faction illisible n'est pas sondée par erreur."""
    return not factions or len(factions) >= len(FACTIONS) or entry.get("faction") in factions


def pick_targets(entries: list[dict], records: dict, method: str, delay_hours: int, now: datetime, reuse: bool = False,
                 factions: list[str] | None = None, nearest_first: bool = False) -> list[dict]:
    """Planètes d'Errants à tenter, dans l'ordre du classement (celui de la planète de départ) ou, avec `nearest_first` (GRAZI-203), de la
    plus proche à la plus lointaine (un Drone ou une Sonde coûte des RT selon la distance) ; sans celles déjà sondées ni celles d'une
    faction non cochée (aucun Drone ni Sonde n'y part)."""
    left = [e for e in entries if wanted_faction(e, factions) and not is_fresh(records.get(e["address"]), method, delay_hours, now, reuse)]
    if nearest_first:  # tri stable : à distance égale (ou inconnue, rejetée en fin), l'ordre du classement est gardé
        left.sort(key=lambda e: e["distance"] if isinstance(e.get("distance"), (int, float)) else float("inf"))
    return left


def idle_session() -> dict:
    return {"started": "", "finished": "", "planet": "", "method": "", "count": 0, "probed": 0, "over": 0, "skipped": 0,
            "errors": 0, "message": ""}


class ProbeStore:
    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._settings = copy.deepcopy(DEFAULT_SETTINGS)
        self._records: dict[str, dict] = {}
        self._sessions: list[dict] = []
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf8"))
            self._settings = validate(raw.get("settings", {}))
            records = raw.get("records") or {}
            self._records = {a: r for a, r in records.items() if isinstance(r, dict) and r.get("status")}
            self._sessions = [s for s in (raw.get("sessions") or []) if isinstance(s, dict)][-MAX_SESSIONS:]
        except (OSError, ValueError, ProbeError, AttributeError):
            pass  # absent ou illisible : valeurs par défaut

    @property
    def persistent(self) -> bool:
        return self._path is not None

    def settings(self) -> dict:
        return copy.deepcopy(self._settings)

    def replace_settings(self, data, known_planets: list[str] | None = None) -> dict:
        self._settings = validate(data, known_planets)
        self._refresh_over()
        self._write()
        return self.settings()

    def records(self) -> dict[str, dict]:
        return self._records

    def sessions(self) -> list[dict]:
        return copy.deepcopy(self._sessions)

    def record(self, address: str, entry: dict, status: str, method: str, resources: dict | None = None,
               over: bool = False, report_at: str = "", session_id: str = "") -> None:
        self._records[address] = {"address": address, "name": entry["name"], "planet": entry["planet"], "faction": entry.get("faction", ""),
                                  "points": entry.get("points"), "status": status, "method": method, "at": _now().strftime(STAMP),
                                  "resources": resources, "over": over and status == DONE, "report_at": report_at, "session_id": session_id}
        self._write()

    def set_attacked(self, address: str, attacked: bool) -> bool:
        """Marque (ou démarque) un Errant retenu comme « déjà attaqué » : la ligne est barrée à l'écran. Faux si la planète est inconnue.
        Un nouveau sondage de la planète remplace le rapport, donc efface la marque (les ressources ont pu changer)."""
        record = self._records.get(address)
        if record is None or record["status"] != DONE:
            return False
        record["attacked"] = bool(attacked)
        self._write()
        return True

    def clear_probed(self) -> int:
        """Oublie toutes les planètes déjà sondées (donc vide aussi la liste des Errants retenus, qui en est tirée) et renvoie leur nombre.
        Les réglages et l'historique des séances sont gardés : seule la mémoire « déjà sondé » repart de zéro (GRAZI-219)."""
        count = len(self._records)
        self._records = {}
        self._write()
        return count

    def clear_list(self) -> int:
        """GRAZI-264 : « Vider la liste » — cache les Errants retenus à l'écran mais garde la mémoire : ces planètes ne sont pas resondées
        pendant le délai. Renvoie le nombre de lignes retirées de la liste."""
        shown = self.retained()
        for record in self._records.values():
            record["hidden"] = True
        self._drop_spent()
        self._write()
        return len(shown)

    def clear_memory(self) -> int:
        """GRAZI-264 : « Vider la mémoire » — les planètes déjà sondées redeviennent sondables tout de suite, mais la liste des Errants
        retenus reste affichée. Renvoie le nombre de planètes oubliées."""
        count = sum(1 for r in self._records.values() if not r.get("forgotten"))
        for record in self._records.values():
            record["forgotten"] = True
        self._drop_spent()
        self._write()
        return count

    def _drop_spent(self) -> None:
        """Une fiche oubliée qui n'est plus montrée (cachée, ou jamais listée : refus, erreur) ne sert plus à rien : on la supprime."""
        self._records = {a: r for a, r in self._records.items()
                         if not (r.get("forgotten") and (r.get("hidden") or r["status"] != DONE))}

    def add_session(self, session: dict) -> None:
        for record in self._records.values():
            if session.get("session_id") and record.get("session_id") == session["session_id"]:
                record["session_label"] = f"session {session['planet']} - {session['started'][:5]}"
        self._sessions = (self._sessions + [copy.deepcopy(session)])[-MAX_SESSIONS:]
        self._write()

    def retained(self) -> list[dict]:
        """Planètes dont le dernier rapport atteint un minimum (et non cachées par « Vider la liste »), la plus récente en premier
        (le jeu date le rapport à la minute)."""
        found = [r for r in self._records.values() if r["status"] == DONE and r["over"] and not r.get("hidden")]
        return sorted(found, key=lambda r: r["at"], reverse=True)

    def available(self, entries: list[dict], reuse: bool = False) -> int:
        """Nombre de planètes de la liste qui seraient tentées maintenant (aperçu avant le lancement)."""
        s = self._settings
        return len(pick_targets(entries, self._records, s["method"], s["delay_hours"], _now(), reuse, s["factions"]))

    def _refresh_over(self) -> None:
        """Recalcule « retenu » avec les minimums actuels, sans resonder : changer un seuil met la liste à jour."""
        for record in self._records.values():
            if record["status"] == DONE and record.get("resources"):
                record["over"] = exceeds(record["resources"], self._settings["minimums"])

    def _write(self) -> None:
        if not self._path:
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".probes-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"settings": self._settings, "records": self._records, "sessions": self._sessions}, f, ensure_ascii=False)
            os.replace(tmp, self._path)
        except OSError:
            pass  # l'enregistrement est facultatif : le bot continue en mémoire


def stamp_now() -> str:
    return _now().strftime(STAMP)

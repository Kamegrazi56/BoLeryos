"""Quêtes quotidiennes : relevé de ce que le bot a vu sur les cartes (`quest_seen.json`, par instance).

Le jeu ne publie ni la liste des objectifs de chaque niveau ni ses barèmes autrement que par les cartes tirées chaque jour
(9 par jour, quelques-unes de plus avec les actualisations). Le bot note donc, pour chaque type et chaque gain d'XP vu, les
objectifs rencontrés, les Échos, la durée et la date : la liste se complète au fil des jours, sans rien inventer.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .planning import TIMEZONE
from .quest_catalog import PERCENT_KEYS, kind_of, objective_of

FILE_NAME = "quest_seen.json"
MAX_OBJECTIVES = 12  # par type et par niveau : un barème contient quelques valeurs, pas des centaines


class QuestSeen:
    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._data: dict[str, dict[str, dict]] = {}
        if self._path is not None:
            try:
                saved = json.loads(self._path.read_text(encoding="utf8"))
                if isinstance(saved, dict):
                    self._data = {k: v for k, v in saved.items() if isinstance(v, dict)}
                    self._purge_computed_values()
            except (OSError, ValueError):
                pass

    def _purge_computed_values(self) -> None:
        """Retire d'un ancien relevé les valeurs calculées par le jeu après acceptation (type en pourcentage, objectif sans « % »)."""
        for key in PERCENT_KEYS & set(self._data):
            for level in self._data[key].values():
                if isinstance(level, dict) and isinstance(level.get("objectives"), list):
                    level["objectives"] = [o for o in level["objectives"] if "%" in o]

    def get(self) -> dict:
        return json.loads(json.dumps(self._data))

    def record(self, cards: list[dict]) -> int:
        """Note les cartes lues (type connu et gain d'XP lisible). Renvoie le nombre de nouveautés (niveau ou objectif jamais vu)."""
        today, new = datetime.now(TIMEZONE).strftime("%Y-%m-%d"), 0
        for card in cards:
            kind, xp = kind_of(card["title"]), card.get("xp")
            if kind is None or not isinstance(xp, int):
                continue
            level = self._data.setdefault(kind.key, {}).setdefault(str(xp), {"echos": card.get("echos"), "duration": card.get("duration") or "", "objectives": []})
            level.update(echos=card.get("echos"), duration=card.get("duration") or level["duration"], last_seen=today)
            objective = objective_of(card["title"])
            if kind.key in PERCENT_KEYS and "%" not in objective:
                objective = ""  # valeur calculée par le jeu après acceptation : pas l'objectif du niveau
            if objective and objective not in level["objectives"] and len(level["objectives"]) < MAX_OBJECTIVES:
                level["objectives"].append(objective)
                new += 1
            elif not level["objectives"] and not objective:
                level["objectives"] = []
        if new or cards:
            self._save()
        return new

    def _save(self) -> None:
        if not self._path:
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".quest-seen-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            pass


def merge_seen(surveys: list[dict]) -> dict:
    """Réunit les relevés de plusieurs instances (même jeu, même catalogue de quêtes) : par type et par gain d'XP, les objectifs vus
    sur l'une ou l'autre, la date la plus récente. Aucune instance n'est modifiée : c'est un affichage."""
    out: dict[str, dict[str, dict]] = {}
    for survey in surveys:
        for key, levels in survey.items():
            for xp, level in levels.items():
                got = out.setdefault(key, {}).setdefault(xp, {"echos": level.get("echos"), "duration": level.get("duration", ""), "objectives": [], "last_seen": ""})
                for objective in level.get("objectives", []):
                    if objective not in got["objectives"]:
                        got["objectives"].append(objective)
                got["last_seen"] = max(got["last_seen"], level.get("last_seen", ""))
                got["echos"] = got["echos"] if got["echos"] is not None else level.get("echos")
                got["duration"] = got["duration"] or level.get("duration", "")
    return out


def all_surveys(data_dir: str | None, live: dict) -> list[dict]:
    """Les relevés de toutes les instances : celui de l'instance en cours (`live`), puis ceux de chaque dossier d'instance sur le disque.
    Une instance arrêtée n'a pas de bot en mémoire, mais son fichier existe : c'est lui qu'on lit."""
    surveys = [live]
    root = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
    if root is None:
        return surveys
    folders = [root, *sorted(p for p in (root / "instances").glob("*") if p.is_dir())]
    surveys.extend(QuestSeen(str(folder)).get() for folder in folders if (folder / FILE_NAME).exists())
    return surveys


SCAN_DAY_FILE = "quest_auto.json"


def quest_day() -> str:
    """Le jour des quêtes : le jeu tire ses cartes par jour UTC (minuit UTC = 01 h ou 02 h en France)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class QuestScanDay:
    """Jour (UTC) du dernier relevé des quêtes, fait par le bot ou à la demande : le relevé automatique n'a lieu qu'une fois par jour."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / SCAN_DAY_FILE if folder else None
        self._day = ""
        if self._path is not None:
            try:
                saved = json.loads(self._path.read_text(encoding="utf8"))
                self._day = str(saved.get("last_day", "")) if isinstance(saved, dict) else ""
            except (OSError, ValueError):
                pass

    def due(self) -> bool:
        return self._day != quest_day()

    def mark_today(self) -> None:
        self._day = quest_day()
        if self._path:
            try:
                fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".quest-auto-")
                with os.fdopen(fd, "w", encoding="utf8") as f:
                    json.dump({"last_day": self._day}, f)
                os.replace(tmp, self._path)
            except OSError:
                pass

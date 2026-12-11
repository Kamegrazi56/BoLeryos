"""Quêtes quotidiennes : relevé de ce que le bot a vu sur les cartes (`quest_seen.json`, par instance).

Le jeu ne publie ni la liste des objectifs de chaque niveau ni ses barèmes autrement que par les cartes tirées chaque jour
(9 par jour, quelques-unes de plus avec les actualisations). Le bot note donc, pour chaque type et chaque gain d'XP vu, les
objectifs rencontrés, les Échos, la durée et la date : la liste se complète au fil des jours, sans rien inventer.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from .planning import TIMEZONE
from .quest_catalog import kind_of, objective_of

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
            except (OSError, ValueError):
                pass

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

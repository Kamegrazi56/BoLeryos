"""Quêtes quotidiennes : types de quêtes que le bot accepte et types qu'il a le droit d'actualiser (`quests.json`, par instance).

Par défaut (aucun choix enregistré), le bot se comporte comme avant l'onglet de réglages : il accepte les types qu'il sait remplir
avec ses fonctionnalités et actualise les autres. Dès que le joueur enregistre ses cases, seul son choix compte.
Un type absent des deux listes n'est ni accepté ni actualisé : la carte reste telle quelle.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .quest_catalog import QUEST_TYPES

FILE_NAME = "quests.json"
KNOWN = {t.key for t in QUEST_TYPES}


class QuestSettingsError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def defaults() -> dict:
    handled = [t.key for t in QUEST_TYPES if t.features]
    return {"accept": handled, "reroll": [t.key for t in QUEST_TYPES if not t.features]}


def validate(data) -> dict:
    if not isinstance(data, dict):
        raise QuestSettingsError(["Réglages de quêtes illisibles."])
    out: dict[str, list[str]] = {}
    for field in ("accept", "reroll"):
        keys = data.get(field)
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            raise QuestSettingsError([f"Quêtes : la liste « {field} » doit être une liste de types."])
        unknown = sorted(set(keys) - KNOWN)
        if unknown:
            raise QuestSettingsError([f"Quêtes : type inconnu ({', '.join(unknown)})."])
        out[field] = [t.key for t in QUEST_TYPES if t.key in keys]  # ordre du catalogue, sans doublon
    return out


class QuestSettings:
    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._data = defaults()
        self._saved = False
        if self._path is not None:
            try:
                self._data = validate(json.loads(self._path.read_text(encoding="utf8")))
                self._saved = True
            except (OSError, ValueError, QuestSettingsError):
                pass

    @property
    def persistent(self) -> bool:
        return self._path is not None

    @property
    def customized(self) -> bool:
        """Vrai dès que le joueur a enregistré ses propres cases."""
        return self._saved

    def get(self) -> dict:
        return {k: list(v) for k, v in self._data.items()}

    def accepts(self) -> set[str]:
        return set(self._data["accept"])

    def rerolls(self) -> set[str]:
        return set(self._data["reroll"])

    def replace(self, data) -> dict:
        self._data = validate(data)
        self._saved = True
        if self._path:
            try:
                fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".quests-")
                with os.fdopen(fd, "w", encoding="utf8") as f:
                    json.dump(self._data, f, ensure_ascii=False, indent=2)
                os.replace(tmp, self._path)
            except OSError:
                pass
        return self.get()

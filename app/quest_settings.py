"""Quêtes quotidiennes : types de quêtes que le bot accepte et types qu'il a le droit d'actualiser (`quests.json`, par instance).

Par défaut (aucun choix enregistré), le bot se comporte comme avant l'onglet de réglages : il accepte les types qu'il sait remplir
avec ses fonctionnalités et actualise les autres, sauf celles du chantier manuel.
Un type absent des deux listes n'est ni accepté ni actualisé : la carte reste telle quelle.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .quest_catalog import NEVER_ACCEPTED, QUEST_TYPES

FILE_NAME = "quests.json"
KNOWN = {t.key for t in QUEST_TYPES}


class QuestSettingsError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


COLORS = ("Vert", "Bleu", "Violet")
ORDER_MODES = ("xp", "theme")  # « xp » : la carte qui rapporte le plus d'XP d'abord ; « theme » : votre ordre des thèmes d'abord
DEFAULT_MARGIN = 25  # % du temps imparti gardé en réserve avant d'accepter une quête
MAX_MARGIN = 90
FIRST_PRIORITY = "alliance_technology_donations"  # premier type géré « à la faisabilité » (étape 1)


def default_priority() -> list[str]:
    """Types que le bot sait remplir d'abord (les dons d'alliance en tête), puis les autres, dans l'ordre du catalogue."""
    handled = [t.key for t in QUEST_TYPES if t.features and t.key != FIRST_PRIORITY]
    return [FIRST_PRIORITY, *handled, *(t.key for t in QUEST_TYPES if not t.features)]


def defaults() -> dict:
    handled = [t.key for t in QUEST_TYPES if t.features and t.key not in NEVER_ACCEPTED]
    # Le passage au chantier manuel ne doit pas consommer de nouvelles actualisations.
    return {"accept": handled, "reroll": [t.key for t in QUEST_TYPES if not t.features and t.key not in NEVER_ACCEPTED],
            "margin_percent": DEFAULT_MARGIN, "priority": default_priority(), "levels_off": {}, "order_mode": "xp"}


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
    out["margin_percent"] = _margin(data.get("margin_percent", DEFAULT_MARGIN))
    out["priority"] = _priority(data.get("priority", default_priority()))
    out["levels_off"] = _levels_off(data.get("levels_off", {}))
    order = data.get("order_mode", "xp")
    if order not in ORDER_MODES:
        raise QuestSettingsError(["Quêtes : l'ordre de choix est « xp » (le plus d'XP d'abord) ou « theme » (votre ordre des thèmes d'abord)."])
    out["order_mode"] = order
    return out


def _levels_off(data) -> dict[str, list[str]]:
    """Niveaux décochés par type : {type: ["Vert", …]}. Un type absent a ses trois niveaux cochés."""
    if not isinstance(data, dict):
        raise QuestSettingsError(["Quêtes : les niveaux décochés doivent être donnés par type."])
    out: dict[str, list[str]] = {}
    for key, colors in data.items():
        if key not in KNOWN or not isinstance(colors, list) or any(c not in COLORS for c in colors):
            raise QuestSettingsError([f"Quêtes : niveaux illisibles pour « {key} » (Vert, Bleu ou Violet)."])
        kept = [c for c in COLORS if c in colors]
        if kept:
            out[key] = kept
    return out


def _margin(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_MARGIN:
        raise QuestSettingsError([f"Quêtes : la marge de sécurité est un nombre entier de 0 à {MAX_MARGIN} (% du temps imparti)."])
    return value


def _priority(keys) -> list[str]:
    """Ordre de priorité entre types : l'ordre donné d'abord, puis les types absents dans l'ordre par défaut."""
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise QuestSettingsError(["Quêtes : la priorité doit être une liste de types."])
    unknown = sorted(set(keys) - KNOWN)
    if unknown:
        raise QuestSettingsError([f"Quêtes : type inconnu dans la priorité ({', '.join(unknown)})."])
    first = list(dict.fromkeys(keys))
    return [*first, *(k for k in default_priority() if k not in first)]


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
        return json.loads(json.dumps(self._data))

    def accepts(self) -> set[str]:
        return set(self._data["accept"]) - NEVER_ACCEPTED

    def rerolls(self) -> set[str]:
        return set(self._data["reroll"])

    def margin_percent(self) -> int:
        return self._data["margin_percent"]

    def levels_off(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self._data["levels_off"].items()}

    def order_mode(self) -> str:
        return self._data["order_mode"]

    def priority(self) -> list[str]:
        return list(self._data["priority"])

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

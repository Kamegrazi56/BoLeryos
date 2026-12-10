"""Exploration automatique : mémoire du poids et du fret de chaque unité, et de ce qui a été envoyé (GRAZI-224).

Lire le poids et le fret d'une unité coûte des saisies sur la page (« 1 » puis « 0 » dans son champ). Ces valeurs ne changent
pas d'un passage à l'autre : le bot les garde dans `<data_dir>/exploration_units.json` et ne les remesure que si une unité est
inconnue ou si la relecture du panneau, après saisie, ne correspond pas à ce que la mémoire laissait prévoir.
Le plafond de gains n'est JAMAIS gardé : il est relu sur la page à chaque lancement (il varie avec les recherches).
Le fichier garde aussi, par planète, le dernier envoi (quantités, poids, gain par rapport au plafond, fret).
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path

FILE_NAME = "exploration_units.json"


class UnitMemory:
    """Poids et fret d'UNE unité, rapport gain/poids du jeu, dernier envoi par planète."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._units: dict[str, dict] = {}
        self._ratio = 0.0
        self._sent: dict[str, dict] = {}
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf8"))  # type: ignore[union-attr]
        except (OSError, ValueError):
            return  # absent ou illisible : tout sera remesuré
        if not isinstance(saved, dict):
            return
        units, ratio, sent = saved.get("units"), saved.get("ratio"), saved.get("sent")
        if isinstance(units, dict) and all(isinstance(v, dict) and isinstance(v.get("weight"), int) and isinstance(v.get("cargo"), int)
                                           for v in units.values()) and isinstance(ratio, (int, float)):
            self._units, self._ratio = units, float(ratio)
        if isinstance(sent, dict):
            self._sent = {k: v for k, v in sent.items() if isinstance(v, dict)}

    @property
    def ratio(self) -> float:
        return self._ratio

    def unit(self, name: str) -> dict | None:
        found = self._units.get(name)
        return dict(found) if found else None

    def remember(self, measured: dict[str, tuple[int, int]], ratio: float) -> None:
        """Enregistre les unités mesurées ({nom: (poids, fret)}) et le rapport gain/poids lu avec elles."""
        for name, (weight, cargo) in measured.items():
            self._units[name] = {"weight": weight, "cargo": cargo}
        if ratio > 0:
            self._ratio = ratio
        self._save()

    def forget(self) -> None:
        """Oublie poids, fret et rapport (la relecture ne correspondait pas) ; le dernier envoi de chaque planète est gardé."""
        self._units, self._ratio = {}, 0.0
        self._save()

    def record_sent(self, planet: str, plan: dict[str, int], weight: int, gain: int, cap: int, cargo: int, copies: int) -> dict:
        entry = {"at": time.time(), "plan": dict(plan), "weight": weight, "gain": gain, "cap": cap, "cargo": cargo, "copies": copies}
        self._sent[planet] = entry
        self._save()
        return dict(entry)

    def last_sent(self, planet: str) -> dict | None:
        found = self._sent.get(planet)
        return copy.deepcopy(found) if found else None

    def _save(self) -> None:
        if not self._path:
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".exploration-units-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"units": self._units, "ratio": self._ratio, "sent": self._sent}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            pass  # l'enregistrement est facultatif : le bot continue en mémoire

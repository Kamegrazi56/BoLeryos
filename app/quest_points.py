"""Quêtes « Augmenter vos points de <catégorie> de X % » : mesure de ce que le bot sait gagner, puis acceptation d'après la mesure.

Le jeu ne dit pas combien de points rapporte une dépense. Mais une carte **acceptée** affiche la valeur qu'il a calculée (vu sur Kael :
« de 4 % » devient « 8 922 », avec une progression « 1 200/8 922 »). Le bot s'en sert pour **mesurer**, sans rien supposer :
  - la **base** de points de la catégorie = objectif calculé ÷ pourcentage ;
  - la **vitesse** du bot = points gagnés par heure, entre deux lectures de la progression d'une quête qu'il a acceptée, et à la réussite
    (objectif ÷ temps écoulé : un minimum, la quête a pu être réussie plus tôt).
Tant qu'il n'a pas assez de mesures (MIN_SAMPLES), une catégorie n'est **pas acceptée**, sauf la plus petite carte (verte, 200 XP) : le bot l'accepte
**une à la fois par catégorie** pour apprendre. Ensuite : accepté si vitesse médiane × durée (marge déduite) ≥ pourcentage × base.
Catégories gérées : bâtiments (Constructions), technologies (Recherches), population / armée (Recrutement), vaisseaux / composants
(Assemblages, Composants). Défense et appareils : pas de fonction du bot, jamais acceptées.
Ce module : calculs purs + `PointsLedger` (fichier `quest_points.json`, par instance).
"""

from __future__ import annotations

import json
import os
import statistics
import tempfile
from pathlib import Path

MIN_SAMPLES = 3  # mesures de vitesse nécessaires avant de se fier à la mesure
MAX_SAMPLES = 12
MIN_INTERVAL_SECONDS = 600  # deux lectures plus proches ne donnent pas une vitesse fiable
LEARNING_XP = 200  # seule la plus petite carte (verte) est acceptée pour apprendre
POINTS_KEYS = frozenset({"gain_building_points", "gain_technology_points", "gain_population_points", "gain_ship_component_points"})
FILE_NAME = "quest_points.json"


def judge_points(pct: float, window_min: float, margin_pct: int, base: float | None, rates: list[float], xp: int | None, learning_open: bool) -> dict:
    """Verdict « accept » ou « no » pour une carte de points en pourcentage, d'après les mesures (voir l'en-tête du module)."""
    if base is None or len(rates) < MIN_SAMPLES:
        if learning_open and xp == LEARNING_XP:
            return {"verdict": "accept", "reason": f"mesure en cours ({len(rates)}/{MIN_SAMPLES}) : la plus petite carte est acceptée pour mesurer ce que le bot gagne"}
        return {"verdict": "no", "reason": f"mesure en cours ({len(rates)}/{MIN_SAMPLES}) : pas assez de mesures pour accepter cette carte"
                + ("" if xp == LEARNING_XP else " (seule la plus petite carte sert à apprendre)")}
    rate = statistics.median(rates)
    capacity = rate * (window_min / 60.0) * (100 - margin_pct) / 100.0
    need = pct / 100.0 * base
    detail = f"{capacity:,.0f} points estimés pour {need:,.0f} demandés (vitesse mesurée {rate:,.0f} points/h, base {base:,.0f}, marge {margin_pct} %)".replace(",", " ")
    if capacity >= need:
        return {"verdict": "accept", "reason": "faisable : " + detail}
    return {"verdict": "no", "reason": "pas faisable : " + detail}


class PointsLedger:
    """Mesures par catégorie : base de points, vitesses observées, dernière lecture de progression."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._data: dict[str, dict] = {}
        if self._path is not None:
            try:
                saved = json.loads(self._path.read_text(encoding="utf8"))
                if isinstance(saved, dict) and isinstance(saved.get("categories"), dict):
                    self._data = {k: v for k, v in saved["categories"].items() if k in POINTS_KEYS and isinstance(v, dict)}
            except (OSError, ValueError):
                pass

    def get(self) -> dict:
        return json.loads(json.dumps(self._data))

    def state(self, key: str) -> dict:
        entry = self._data.get(key, {})
        return {"base": entry.get("base"), "rates": list(entry.get("rates", []))}

    def _entry(self, key: str) -> dict:
        return self._data.setdefault(key, {"base": None, "rates": [], "last": None})

    def observe(self, key: str, pct: float, value: float, target: float, now: float) -> None:
        """Lecture de la progression d'une quête acceptée : met à jour la base et ajoute une vitesse si la lecture précédente est assez ancienne."""
        entry = self._entry(key)
        if pct > 0 and target > 0:
            entry["base"] = target / (pct / 100.0)
        last = entry.get("last")
        if last and last.get("target") == target and value >= last["value"] and now - last["at"] >= MIN_INTERVAL_SECONDS:
            self._add_rate(entry, (value - last["value"]) / ((now - last["at"]) / 3600.0))
            entry["last"] = {"at": now, "value": value, "target": target}
        elif not last or last.get("target") != target or now - last["at"] >= MIN_INTERVAL_SECONDS:
            entry["last"] = {"at": now, "value": value, "target": target}
        self._save()

    def completed(self, key: str, target: float, accepted_at: float, now: float) -> None:
        """Quête réussie : objectif ÷ temps écoulé depuis l'acceptation (vitesse minimale : elle a pu être réussie plus tôt)."""
        if target > 0 and now - accepted_at >= MIN_INTERVAL_SECONDS:
            self._add_rate(self._entry(key), target / ((now - accepted_at) / 3600.0))
            self._entry(key)["last"] = None
            self._save()

    @staticmethod
    def _add_rate(entry: dict, rate: float) -> None:
        entry["rates"] = [*entry.get("rates", []), round(rate, 2)][-MAX_SAMPLES:]

    def _save(self) -> None:
        if not self._path:
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".quest-points-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"categories": self._data}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            pass

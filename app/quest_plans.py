"""Quêtes quotidiennes : faisabilité d'une quête dans le temps imparti, et suivi des quêtes que le bot a acceptées pour les remplir.

Étape 1 (dons d'alliance) : le bot n'accepte une carte « Faire don de technologies d'alliance : N » que s'il peut donner N jetons avant
l'expiration, en tenant compte (a) des jetons en stock et de leur retour (un toutes les 2 h environ, 6 au plus), (b) du planning du bot
(il ne donne que pendant ses plages), (c) d'une marge de sécurité réglable. Les dons faits avant l'acceptation ne comptent pas : si ce
n'est pas encore faisable mais que ça le sera en laissant les jetons s'accumuler, le bot met les dons de jetons en pause et attend.
Les fonctions de ce module sont pures (elles ne touchent ni au jeu ni au disque), sauf `QuestPlans` qui garde les quêtes en cours.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import planning

REGEN_MINUTES = 120  # un jeton d'alliance revient environ toutes les 2 h
TOKEN_CAP = 6  # six jetons au plus en stock : au-delà, le jeton qui revient est perdu
WAIT_HORIZON_MINUTES = 12 * 60  # on n'attend pas plus de 12 h pour pouvoir accepter
WAIT_STEP_MINUTES = 5
PLAN_FILE = "quest_plans.json"


def parse_hours(text: str) -> float | None:
    """Durée affichée par la carte (« 8 h », « 45 min », « 1 h 30 min ») en heures ; None si illisible."""
    flat = text.lower()
    hours = re.search(r"(\d+(?:[.,]\d+)?)\s*h", flat)
    minutes = re.search(r"(\d+)\s*min", flat)
    if not hours and not minutes:
        return None
    return (float(hours.group(1).replace(",", ".")) if hours else 0.0) + (int(minutes.group(1)) / 60 if minutes else 0.0)


def target_of(objective: str) -> int | None:
    """Le nombre à atteindre écrit sur la carte (« 9 », « 5 000 »), ou None."""
    digits = re.sub(r"\s", "", objective)
    found = re.search(r"\d+", digits)
    return int(found.group(0)) if found else None


def parse_countdown(text: str) -> int | None:
    """« 1h 40m » → 100 (minutes) ; None si rien n'est lisible."""
    flat = text.lower()
    h, m, s = (re.search(rf"(\d+)\s*{u}", flat) for u in ("h", "m", "s"))
    if not (h or m or s):
        return None
    return (int(h.group(1)) * 60 if h else 0) + (int(m.group(1)) if m else 0) + (1 if s and int(s.group(1)) else 0)


def make_online(settings: dict, now: datetime, ignore_planning: bool = False) -> Callable[[int], bool]:
    """`online(m)` : le bot est-il en plage `m` minutes après `now` ? Sans planning actif (ou s'il est ignoré), toujours oui."""
    if ignore_planning or not settings.get("enabled"):
        return lambda m: True
    spans = planning.windows(settings, now.date() - timedelta(days=1), 3)
    return lambda m: any(start <= now + timedelta(minutes=m) < end for start, end in spans)


def simulate(target: int, window_min: float, tokens: int, next_in: int, online: Callable[[int], bool], margin_pct: int,
             regen: int = REGEN_MINUTES, cap: int = TOKEN_CAP) -> tuple[bool, int | None]:
    """Accepter à l'instant 0 : les `target` dons sont-ils faits avant la fin du temps imparti, marge déduite ? Le bot donne tous ses
    jetons dès qu'il est en plage ; un jeton qui revient alors que le stock est plein est perdu. Renvoie (réussi, minute de fin)."""
    horizon = int(window_min * (100 - margin_pct) / 100)
    donated, arrival = 0, next_in
    for t in range(horizon + 1):
        if t == arrival:
            tokens, arrival = min(cap, tokens + 1), arrival + regen
        if online(t) and tokens > 0:
            donated, tokens = donated + tokens, 0
        if donated >= target:
            return True, t
    return False, None


def verdict(target: int, window_min: float, tokens: int, next_in: int, online: Callable[[int], bool], margin_pct: int) -> dict:
    """« accept » (faisable maintenant), « wait » (faisable en laissant les jetons s'accumuler : `accept_in` minutes) ou « no »."""
    ok, done = simulate(target, window_min, tokens, next_in, online, margin_pct)
    if ok:
        return {"verdict": "accept", "accept_in": 0, "done_in": done, "reason": f"faisable maintenant (fin vers +{done} min)"}
    for wait in range(WAIT_STEP_MINUTES, WAIT_HORIZON_MINUTES + 1, WAIT_STEP_MINUTES):
        if not online(wait):
            continue  # on n'accepte que pendant une plage
        arrived = 0 if wait < next_in else (wait - next_in) // REGEN_MINUTES + 1
        held = min(TOKEN_CAP, tokens + arrived)
        until_next = next_in + arrived * REGEN_MINUTES - wait
        ok, done = simulate(target, window_min, held, until_next, lambda m, w=wait: online(w + m), margin_pct)
        if ok:
            return {"verdict": "wait", "accept_in": wait, "done_in": done, "reason": f"faisable dans {wait} min si les jetons s'accumulent"}
    return {"verdict": "no", "accept_in": None, "done_in": None, "reason": "pas faisable dans le temps imparti (planning et marge compris)"}


class QuestPlans:
    """Quêtes que le bot a acceptées et qu'il doit remplir : {type, titre, objectif, heure d'acceptation, expiration, prochain jeton}."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / PLAN_FILE if folder else None
        self._plans: list[dict] = []
        if self._path is not None:
            try:
                saved = json.loads(self._path.read_text(encoding="utf8"))
                if isinstance(saved, dict) and isinstance(saved.get("plans"), list):
                    self._plans = [p for p in saved["plans"] if isinstance(p, dict) and {"key", "title", "expires_at"} <= set(p)]
            except (OSError, ValueError):
                pass

    def get(self) -> list[dict]:
        return [dict(p) for p in self._plans]

    def add(self, key: str, title: str, target: int, window_h: float, next_token_at: float | None = None, **extra) -> dict:
        now = time.time()
        plan = {"key": key, "title": title, "target": target, "accepted_at": now, "expires_at": now + window_h * 3600, "next_token_at": next_token_at, **extra}
        self._plans = [p for p in self._plans if p["title"] != title] + [plan]
        self._save()
        return dict(plan)

    def update(self, title: str, **fields) -> None:
        for plan in self._plans:
            if plan["title"] == title:
                plan.update(fields)
        self._save()

    def drop(self, title: str) -> None:
        self._plans = [p for p in self._plans if p["title"] != title]
        self._save()

    def _save(self) -> None:
        if not self._path:
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".quest-plans-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"plans": self._plans}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            pass

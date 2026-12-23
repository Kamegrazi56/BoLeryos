"""Attaques d'alliance choisies dans Opérations, indépendamment des flottes personnelles."""

from __future__ import annotations

import re

from .combat_recycle import CombatRecycleError, MAX_JOBS, SAME_COMBAT_SECONDS
from .foundry import build_operation, is_foundry

# La carte peut disparaître au moment de la résolution, avec un léger décalage d’horloge.
RESOLUTION_MARGIN_SECONDS = 5


def group_choices(cards: list[dict], now: float) -> list[dict]:
    choices = []
    for card in cards:
        if not re.search(r"\battaque group[ée]e\b", card.get("title", ""), re.I):
            continue
        op = build_operation(card, now)
        if not op or not op["target"] or is_foundry(op["target"]) or op["resolving"] or op["engagement_at"] <= now:
            continue
        choices.append({"id": f"group|{op['address']}@{op['engagement_at']}", "target": op["address"],
                        "to": op["target"], "combat_at": op["engagement_at"], "seen_at": now})
    return sorted(choices, key=lambda c: c["combat_at"])


def overlaps(a: dict, b: dict) -> bool:
    return a["target"] == b["target"] and abs(a["combat_at"] - b["combat_at"]) <= SAME_COMBAT_SECONDS


def schedule_group(jobs: list[dict], choices: list[dict], choice_id: str, source: str, delay: int, now: float) -> list[dict]:
    choice = next((c for c in choices if c["id"] == choice_id), None)
    if not choice or choice["combat_at"] <= now:
        raise CombatRecycleError(["Relisez les attaques groupées et choisissez une attaque à venir."])
    if any(overlaps(job, choice) for job in jobs):
        raise CombatRecycleError(["Un combat est déjà suivi sur cette cible à moins de cinq minutes de cet impact."])
    if len(jobs) >= MAX_JOBS:
        raise CombatRecycleError(["Le suivi est plein. Attendez la suppression des anciens combats."])
    return [*jobs, {**choice, "mode": "group", "key": f"group|{choice['target']}", "source": source, "from": "",
                    "depart_at": choice["combat_at"] + delay, "state": "", "note": "", "counts": {},
                    "sent_at": None}]


def refresh_groups(jobs: list[dict], choices: list[dict], delay: int, now: float) -> None:
    """Ne suit que les attaques programmées par le joueur, même si d'autres cartes apparaissent."""
    for job in jobs:
        if job["mode"] != "group" or job["state"] or job["combat_at"] <= now:
            continue
        matches = [c for c in choices if overlaps(job, c) and c["to"] == job["to"]]
        if len(matches) == 1:
            at = matches[0]["combat_at"]
            job.update(combat_at=at, depart_at=at + delay, seen_at=now)
        elif len(matches) > 1 or job["combat_at"] > now + RESOLUTION_MARGIN_SECONDS:
            job.update(state="skipped", note="attaque groupée introuvable ou ambiguë dans Opérations")

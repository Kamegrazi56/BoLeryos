"""Quêtes quotidiennes : « fiches » de faisabilité par type de quête (étapes 2 et suivantes, un type à la fois).

Principe commun à tous les types : avant d'accepter une carte, le bot estime **ce que ses fonctionnalités réglées peuvent accomplir dans le
temps imparti** (durée de la carte réduite de la marge de sécurité), en comptant seulement les moments où il est en plage du planning, et
n'accepte que si l'estimation atteint l'objectif. Un type absent de ce module garde l'ancien comportement (voir `quests.decide`) ; les
dons d'alliance, qui demandent en plus d'attendre et de mettre les dons en pause, ont leur propre calcul (`quest_plans`).

Règle du jeu (wiki, « Quand une action compte pour une quête journalière ? ») : une action compte si elle se **résout** entre
l'acceptation et l'expiration : une Fouille ou une exploration partie avant l'acceptation compte donc si elle se termine dans la fenêtre.

Ce module ne contient que des calculs purs (aucun accès au jeu ni au disque) ; la lecture des réglages et de l'état du bot est faite par
`quests.QuestPass`. Estimation **prudente** : ce qui est inconnu (compteurs jamais lus, fonctionnalité désactivée) compte pour zéro.
Étape 2 : Fouilles (nombre et heures cumulées) et Explorations (nombre et heures cumulées).
Étape 3 : Forages, Constructions de bâtiments et Recherches : on ne compte que ce dont l'heure de fin est **connue** (voir `ends_capacity`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

STEP_MINUTES = 5  # résolution pour trouver le prochain moment où le bot est en plage

# type de quête → (fonctionnalité du bot, « count » : nombre d'actions terminées, « hours » : heures cumulées d'actions terminées)
FORECAST_TYPES: dict[str, tuple[str, str]] = {
    "finish_excavations": ("excavations", "count"),
    "finish_excavation_hours": ("excavations", "hours"),
    "finish_explorations_all": ("explorations", "count"),
    "finish_explorations_pillars": ("explorations", "count"),
    "finish_explorations_fleet": ("explorations", "count"),
    "finish_exploration_hours": ("explorations", "hours"),
    "finish_mining_operations": ("minings", "count"),
    "finish_buildings": ("constructions", "count"),
    "finish_technologies": ("researches", "count"),
}


@dataclass(frozen=True)
class Capacity:
    count: int  # actions terminées dans la fenêtre
    hours: float  # leur durée cumulée


def _first_online(start: float, horizon: float, online: Callable[[int], bool]) -> float | None:
    """Première minute ≥ `start` (et ≤ `horizon`) où le bot est en plage ; None s'il n'y en a pas."""
    m = int(start)
    while m <= horizon:
        if online(m):
            return float(m)
        m += STEP_MINUTES
    return None


def excavation_capacity(slots: list[dict], tracked: list[dict], now: float, horizon_min: float, online: Callable[[int], bool],
                        delay_min: float = 0.0) -> Capacity:
    """Fouilles terminées dans la fenêtre. Chaque Fouille réglée (`slots` : planète, index, durée en heures) fait des cycles : lancement
    (quand le bot est en plage), durée, puis délai avant relance. Une Fouille suivie en cours (`tracked` : planète, slot, end) se termine à
    son heure et compte si elle tombe dans la fenêtre."""
    count, hours = 0, 0.0
    for slot in slots:
        duration = slot["duration"] * 60.0
        running = next((t for t in tracked if t["planet"] == slot["planet"] and t.get("slot") == slot["index"] and t["end"] > now), None)
        start = 0.0
        if running is not None:
            done = (running["end"] - now) / 60.0
            if done > horizon_min:
                continue
            count, hours, start = count + 1, hours + running["duration"], done + delay_min
        while True:
            launch = _first_online(start, horizon_min, online)
            if launch is None or launch + duration > horizon_min:
                break
            count, hours, start = count + 1, hours + duration / 60.0, launch + duration + delay_min
    return Capacity(count, hours)


def exploration_capacity(lines: list[tuple[int, float]], active: int, active_max: int, daily: int, daily_max: int, horizon_min: float,
                         online: Callable[[int], bool], delay_min: float = 2.0) -> Capacity:
    """Explorations terminées dans la fenêtre. `lines` : (expéditions simultanées, durée en heures) de chaque envoi réglé. Limites du jeu :
    places d'exploration actives libres et quota quotidien restant. Les explorations déjà en route ne sont pas comptées (heure de retour
    inconnue) : estimation prudente."""
    free = max(0, active_max - active)
    quota = max(0, daily_max - daily)
    count, hours = 0, 0.0
    for copies, duration_h in lines:
        slots, duration = min(copies, free), duration_h * 60.0
        free -= slots
        start = 0.0
        while slots > 0:
            launch = _first_online(start, horizon_min, online)
            if launch is None or launch + duration > horizon_min:
                break
            count, hours, start = count + slots, hours + slots * duration_h, launch + duration + delay_min
    if count > quota:  # le quota du jour borne le total : on garde les explorations les plus courtes d'abord n'est pas nécessaire (prudence)
        hours = hours * quota / count
        count = quota
    return Capacity(count, hours)


def ends_capacity(ends: list[float], now: float, horizon_min: float) -> Capacity:
    """Actions dont la fin est connue et tombe dans la fenêtre (`ends` : heures de fin en epoch). Pour les Forages (la flotte revient seule : fin
    connue seulement au retour), les Constructions (fin de la file de chaque planète) et les Recherches (fin de la recherche en cours), le
    bot ne connaît pas la durée des actions qu'il lancerait ensuite : elles ne sont pas comptées (estimation prudente)."""
    return Capacity(sum(1 for t in ends if now < t <= now + horizon_min * 60.0), 0.0)


def judge(key: str, objective: int, window_min: float, margin_pct: int, capacity: Capacity | None, why_unknown: str = "") -> dict:
    """Verdict « accept » ou « no » d'après la capacité estimée ; pas d'attente à calculer pour ces types : accepter plus tôt compte plus
    d'actions (celles déjà en route comptent si elles se terminent dans la fenêtre)."""
    kind = FORECAST_TYPES[key][1]
    unit = "action(s)" if kind == "count" else "h"
    horizon = int(window_min * (100 - margin_pct) / 100)
    if capacity is None:
        return {"verdict": "no", "accept_in": None, "reason": why_unknown or "capacité inconnue : non acceptée"}
    got = capacity.count if kind == "count" else round(capacity.hours, 1)
    if got >= objective:
        return {"verdict": "accept", "accept_in": 0, "reason": f"faisable : {got:g} {unit} estimées pour {objective:g} demandées en {horizon} min (marge comprise)"}
    return {"verdict": "no", "accept_in": None, "reason": f"pas faisable : {got:g} {unit} estimées pour {objective:g} demandées en {horizon} min (marge et planning compris)"}


def gains_verdict(daily: int, daily_max: int, min_share: float) -> dict:
    """Gains d'exploration en % (aléatoires) : acceptés seulement s'il reste au moins `min_share` du quota quotidien d'explorations."""
    if daily_max <= 0:
        return {"verdict": "no", "accept_in": None, "reason": "quota quotidien d'explorations illisible : non acceptée"}
    left = (daily_max - daily) / daily_max
    detail = f"{daily_max - daily}/{daily_max} explorations restantes aujourd'hui ({left:.0%}, il en faut au moins {min_share:.0%})"
    if left >= min_share:
        return {"verdict": "accept", "accept_in": 0, "reason": "acceptée (gain aléatoire) : " + detail}
    return {"verdict": "no", "accept_in": None, "reason": "trop tard dans la journée : " + detail}

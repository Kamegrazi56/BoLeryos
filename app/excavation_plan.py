"""Plan prévu de l'évènement de Fouilles (GRAZI-289, demande du 18/12/2026) : le bot rejoue ses propres règles de choix
(`excavation_event`) de maintenant à la fin de l'évènement, pour montrer dans l'onglet de l'évènement quelle Fouille partira
quand, pour combien de temps, et la date prévue de chaque objectif.

Hypothèses (affichées avec le plan) : chaque Fouille trouve un site libre, Mira est disponible, le jeu n'ajoute pas de retard,
pas de présence hostile ; le bot relance à la fin + le délai minimal réglé, seulement pendant les plages du planning.
Avant l'ouverture, les objectifs ne sont pas connus : le plan montre la veille puis la recherche du plus d'heures.

Fonctions pures, sans accès au jeu.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from . import planning
from .excavation_event import (GOAL_FAMILIES, MIRA, after_event_night, approach_duration, choose_duration, duration_family,
                               next_event_sleep, pre_event_duration, rotation_duration, veille_departure)
from .excavations import DURATIONS
from .long_excavation import longer_duration, sleep_after

MAX_LAUNCHES = 400  # garde-fou : un évènement de 5 jours avec 10 Fouilles de 3 h en compte bien moins


def _awake(t: float, plan: dict | None) -> float:
    """Heure où le bot peut relancer une Fouille libre à `t` : `t` s'il travaille, sinon le début de la plage suivante.
    `plan` None : le bot travaille tout le temps (planning coupé ou Fouilles hors planning)."""
    if not plan or not plan.get("enabled"):
        return t
    day = datetime.fromtimestamp(t, planning.TIMEZONE).date() - timedelta(days=1)
    spans = [(s.timestamp(), e.timestamp()) for s, e in planning.windows(plan, day, planning.LOOKAHEAD_DAYS)]
    if any(s <= t < e for s, e in spans):
        return t
    later = [s for s, _ in spans if s > t]
    return min(later) if later else t


def _sleep(t: float, plan: dict | None) -> tuple[float, float] | None:
    if not plan:
        return None
    pause = sleep_after(plan, datetime.fromtimestamp(t, planning.TIMEZONE))
    return (pause[0].timestamp(), pause[1].timestamp()) if pause else None


class _Counter:
    """Fouilles réussies par famille (progression lue + Fouilles prévues) et date où chaque objectif est atteint."""

    def __init__(self, goals: list[dict], starts: float, ends: float) -> None:
        self.goal = {g["family"]: g["goal"] for g in goals}
        self.done = {g["family"]: g["progress"] for g in goals}
        self.targets = {g["family"]: sorted(g.get("targets") or [g["goal"]]) for g in goals}
        self.reached = {f: None for f in self.goal}
        self.tiers = {f: [None if t > self.done[f] else starts for t in self.targets[f]] for f in self.goal}  # date de chaque palier
        self.starts, self.ends = starts, ends
        self.hours = 0.0

    def finish(self, hours: int, end: float, mira: bool) -> None:
        if not self.starts <= end <= self.ends:
            return  # finie avant l'ouverture ou après la fin : ne compte pas
        self.hours += hours
        for family in (duration_family(hours), MIRA if mira else None):
            if family in self.done:
                self.done[family] += 1
                self.tiers[family] = [at if at is not None or t > self.done[family] else end
                                      for t, at in zip(self.targets[family], self.tiers[family])]
                if self.reached[family] is None and self.done[family] >= self.goal[family]:
                    self.reached[family] = end

    def left(self, planned: list[dict]) -> dict[str, int]:
        """Restant à faire, Fouilles déjà prévues (pas encore finies) déduites, comme `excavation_event.remaining`."""
        out = {f: self.goal[f] - self.done[f] for f in self.goal}
        for p in planned:
            for family in (duration_family(p["hours"]), MIRA if p["mira"] else None):
                if family in out and p["end"] >= self.starts:
                    out[family] -= 1
        return {f: max(0, v) for f, v in out.items()}


def simulate(event: dict, running: list[dict], slots: int, mira: bool, cut: float | None, delay_s: float, margin_s: float,
             pre: bool, plan: dict | None, now: float, base_hours: int = 3, long_sleep: bool = False,
             event_plan: dict | None = None, arrival: float | None = None) -> dict:
    """Plan prévu jusqu'à la fin de l'évènement.

    `event` : évènement suivi (starts_at, ends_at, goals [{family, progress, goal}]) ; `running` : Fouilles en cours
    [{"end", "duration", "hero"}] ; `slots` : Fouilles en même temps ; `mira` : la Fouille 1 part avec Mira ; `base_hours` :
    durée réglée dans l'onglet Fouilles (utilisée avant la veille) ; `event_plan` : planning propre aux Fouilles pendant
    l'évènement (veille comprise), à la place de `plan` à partir du départ de la veille ; None : jour et nuit (comme le bot) ;
    `arrival` : arrivée de la première vague (défaut : 15 min après l'ouverture).
    Renvoie {"lanes": [[{start, end, hours, phase}]], "goals": [{family, goal, reached}], "hours": total prévu}."""
    starts, ends = event.get("starts_at") or now, event.get("ends_at")
    if not ends or ends <= now or slots < 1:
        return {"lanes": [], "goals": [], "hours": 0}
    counter = _Counter([g for g in event.get("goals") or [] if g["family"] in GOAL_FAMILIES], starts, ends)
    share = 1 - (cut or 0.0)
    lanes: list[list[dict]] = [[] for _ in range(slots)]
    pending: list[dict] = []  # Fouilles prévues pas encore finies : {"end", "hours", "mira"}
    free = [now] * slots
    arrival = arrival or starts + 15 * 60
    window = arrival - 24 * 3600 if pre else starts  # départ de la veille : planning de l'évènement (ou jour et nuit)
    for k, r in enumerate(sorted(running, key=lambda r: r["end"])[:slots]):
        pending.append({"end": r["end"], "hours": r["duration"], "mira": bool(r.get("hero"))})
        free[k] = r["end"] + delay_s
    for _ in range(MAX_LAUNCHES):
        k = min(range(slots), key=lambda i: free[i])
        t = _awake(free[k], plan) if free[k] < window else _awake(free[k], event_plan)
        if free[k] < window and t >= window:  # le bot se réveille pour le départ de la veille
            t = _awake(window, event_plan)
        wake = after_event_night(t, event)
        if wake > t:
            free[k] = wake
            continue
        here = event_plan if t >= window else plan
        if t >= ends:
            break
        for p in [p for p in pending if p["end"] <= t]:
            pending.remove(p)
            counter.finish(p["hours"], p["end"], p["mira"])
        hero = mira and k == 0
        base = _base(base_hours, t, here, delay_s, long_sleep)
        departure = veille_departure(arrival, hero, cut) if pre else 0.0
        if t < departure:  # la place doit être libre au départ de la veille : Fouille raccourcie, ou attente
            shorter = approach_duration(t, base, departure, delay_s)
            if shorter == 0:
                free[k] = departure
                continue
            base = shorter or base
        if t < departure:  # pas encore l'heure de la veille : durée réglée (raccourcie), jamais la Fouille de la veille
            end = t + base * 3600 * (share if hero else 1.0)
            lanes[k].append({"start": t, "end": end, "hours": base, "phase": "réglages", "mira": hero})
            pending.append({"end": end, "hours": base, "mira": hero})
            free[k] = end + delay_s
            continue
        if t >= starts and not counter.goal:  # objectifs illisibles pendant l'évènement : rotation des durées, comme le bot
            choice, phase = _rotation(k, t, ends, margin_s)
        else:
            choice, phase = _choose(hero, counter.left(pending), t, starts, ends, here, delay_s, margin_s, pre, cut, base,
                                    counter.targets)
        if choice is None:
            free[k] = ends  # plus rien d'utile pour cette Fouille avant la fin
            continue
        end = t + choice * 3600 * (share if hero else 1.0)
        lanes[k].append({"start": t, "end": end, "hours": choice, "phase": phase, "mira": hero})
        pending.append({"end": end, "hours": choice, "mira": hero})
        free[k] = end + delay_s
    for p in pending:
        counter.finish(p["hours"], p["end"], p["mira"])
    goals = [{"family": f, "goal": counter.goal[f], "reached": counter.reached[f], "targets": counter.targets[f],
              "tiers": counter.tiers[f]} for f in GOAL_FAMILIES if f in counter.goal]
    return {"lanes": lanes, "goals": goals, "hours": round(counter.hours)}


def _choose(hero: bool, left: dict[str, int], t: float, starts: float, ends: float, plan: dict | None, delay_s: float,
            margin_s: float, pre: bool, cut: float | None, base_hours: int,
            targets: dict[str, list] | None = None) -> tuple[int | None, str]:
    """(durée, phase) comme le bot la choisirait à `t` : « réglages » (avant la veille), « veille », « objectifs » ou
    « heures ». (None, "") : rien d'utile à lancer avant la fin."""
    if t < starts:
        choice = pre_event_duration(hero, t, starts, cut) if pre else None
        return (choice[0], "veille") if choice else (base_hours, "réglages")
    choice = choose_duration(hero, left, t, ends, next_event_sleep(t, _sleep(t, plan)), delay_s, margin_s, targets)
    if choice is None:
        return None, ""
    return choice[0], ("heures" if choice[1].startswith("objectifs faits") else "objectifs")


def _rotation(k: int, t: float, ends: float, margin_s: float) -> tuple[int | None, str]:
    hours = rotation_duration(k)
    return (hours, "objectifs") if t + hours * 3600 + margin_s <= ends else (None, "")


def _base(hours: int, t: float, plan: dict | None, delay_s: float, long_sleep: bool) -> int:
    """Durée réglée, allongée comme le fait le bot avec « Longue fouille pendant sommeil » (dernière Fouille avant la pause)."""
    if not long_sleep or not plan:
        return hours
    longer = longer_duration(hours, DURATIONS, datetime.fromtimestamp(t, planning.TIMEZONE), int(delay_s // 60), plan)
    return longer[0] if longer else hours

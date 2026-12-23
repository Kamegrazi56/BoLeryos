"""Stratégie de l'évènement de Fouilles (GRAZI-289, demande du 18/12/2026) : calculée par le bot, modifiable par le joueur,
puis suivie par le bot.

1. Le joueur choisit l'heure d'arrivée de la première vague le jour de l'ouverture (Fouilles de 24 h de la veille).
2. « Calculer la stratégie » : le bot rejoue ses règles (voir `excavation_plan.simulate`) depuis le départ de la veille,
   avec une pause entre minuit et 6 h dès l’ouverture, et garde la liste des Fouilles prévues place par place (départ, durée). Le joueur peut changer la durée
   d'une Fouille ou la retirer : les départs suivants de la même place se recalent (fin + délai minimal).
3. « Calculer le planning de l'évènement » : les plages d'activité des Fouilles sont tirées des départs prévus (le bot ne
   se réveille que pour lancer).

Pendant l'évènement, une place libre lance la prochaine Fouille prévue de sa place, à l'heure prévue (ou dès qu'elle est
libre si elle est en retard) ; quand la liste est épuisée, les règles habituelles reprennent. Fonctions pures.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .excavation_event import DURATIONS, GOAL_FAMILIES, DEFAULT_MIRA_CUT, after_event_night
from .excavation_event import duration_family, next_tier_cost, remaining, targets_of
from .excavation_plan import _Counter, simulate
from .planning import DAYS, TIMEZONE

WAKE_BEFORE_SECONDS = 10 * 60  # plage d'activité : 10 min avant un départ prévu…
WAKE_AFTER_SECONDS = 20 * 60  # … et 20 min après (le temps de lancer toutes les Fouilles du passage)
EARLY_SECONDS = 2 * 60  # une Fouille prévue peut partir jusqu'à 2 min avant son heure


def lane_keys(slots: list[dict], cap: int) -> list[dict]:
    """Places suivies par la stratégie : la Fouille avec Mira d'abord (comme dans la simulation), puis l'ordre réglé ;
    au plus `cap` (Fouilles actives permises par le jeu)."""
    ordered = sorted(slots, key=lambda w: not w["mira"])
    return [{"planet": w["planet"], "index": w["index"], "mira": bool(w["mira"])} for w in ordered[:cap]]


def compute(event: dict, keys: list[dict], running: list[dict], cut: float | None, delay_s: float, margin_s: float,
            pre: bool, arrival: float, now: float) -> dict:
    """Stratégie calculée : simulation depuis maintenant avec repos nocturne, Fouilles gardées à partir du départ de la veille."""
    mira = bool(keys and keys[0]["mira"])
    sim = simulate(event, running, len(keys), mira, cut, delay_s, margin_s, pre, None, now, arrival=arrival)
    window = arrival - 24 * 3600 if pre else event["starts_at"]
    lanes = []
    for key, items in zip(keys, sim["lanes"]):
        kept = [{"start": round(it["start"]), "hours": it["hours"], "launched": False} for it in items if it["start"] >= window - 60]
        lanes.append({**key, "items": kept})
    return {"event_id": event["id"], "computed_at": now, "arrival": arrival, "delay_s": delay_s, "cut": cut, "lanes": lanes}


def _share(mira: bool, cut: float | None) -> float:
    return 1 - ((cut if cut is not None else DEFAULT_MIRA_CUT) if mira else 0.0)


def sixth_lane(strategy: dict, wanted: list[dict], capacity: int) -> dict | None:
    """Conserve les cinq places choisies, même si leur ordre a changé dans les réglages."""
    lanes = strategy["lanes"]
    if capacity < 6 or len(lanes) != 5:
        return None
    used = {(ln["planet"], ln["index"]) for ln in lanes}
    keys = lane_keys(wanted, len(wanted))
    if len(used) != 5 or not used.issubset({(k["planet"], k["index"]) for k in keys}):
        return None
    for key in keys:
        if (key["planet"], key["index"]) not in used:
            return {**key, "items": [], "supplement": True}
    return None


def missing_duration(event: dict, strategy: dict, tracked: list[dict], now: float, margin: float) -> int | None:
    """Déduit les retours attendus et les départs encore réalisables sur les autres lignes."""
    deadline = event["ends_at"] - margin
    left = remaining(event, [t for t in tracked if t.get("end", 0) <= event["ends_at"]])
    ready = {(t["planet"], t.get("slot")): t.get("ready", t["end"]) for t in tracked}
    for lane in strategy["lanes"]:
        free = max(now, ready.get((lane["planet"], lane["index"]), now))
        for item in lane["items"]:
            if item.get("launched"):
                continue
            end = max(free, item["start"]) + item["hours"] * 3600 * _share(lane["mira"], strategy.get("cut"))
            if end > deadline:
                break
            free = end + strategy.get("delay_s", 0)
            family = duration_family(item["hours"])
            if left.get(family):
                left[family] -= 1
    targets = targets_of(event)
    choices = [h for h in DURATIONS if left.get(duration_family(h)) and now + h * 3600 <= deadline]
    return min(choices, key=lambda h: (next_tier_cost(duration_family(h), h, left, targets), h), default=None)


def rechain(lane: dict, delay_s: float, cut: float | None) -> dict:
    """Après une modification : la première Fouille garde son heure, chaque Fouille suivante non lancée part à la fin de la
    précédente + délai (les Fouilles déjà lancées ne bougent pas)."""
    share = _share(lane["mira"], cut)
    items, out, free = sorted(lane["items"], key=lambda it: it["start"]), [], None
    for it in items:
        start = it["start"] if it.get("launched") or free is None else free
        out.append({**it, "start": round(start)})
        free = start + it["hours"] * 3600 * share + delay_s
    return {**lane, "items": out}


def edit(strategy: dict, lanes: list[dict]) -> dict:
    """Stratégie modifiée par le joueur : durées (3, 6, 12, 24 h) et Fouilles retirées, place par place ; les Fouilles déjà
    lancées ne changent pas. Lève ValueError si une valeur est refusée."""
    known = {(ln["planet"], ln["index"]): ln for ln in strategy["lanes"]}
    out = []
    for lane in lanes:
        base = known.get((lane.get("planet"), lane.get("index")))
        if base is None:
            raise ValueError("place inconnue dans la stratégie")
        items = []
        for it in lane.get("items") or []:
            if it.get("hours") not in DURATIONS:
                raise ValueError("durée de 3, 6, 12 ou 24 heures")
            old = next((b for b in base["items"] if b["start"] == it.get("start")), None)
            items.append(old if old and old.get("launched") else {"start": it.get("start") or 0, "hours": it["hours"], "launched": False})
        out.append(rechain({**base, "items": items}, strategy.get("delay_s", 0), strategy.get("cut")))
    return {**strategy, "lanes": out, "edited": True}


def _check_window(start: int, end: float, event: dict, margin: float, specific: bool) -> None:
    if end > event["ends_at"]:
        raise ValueError("La fouille finirait après la fin de l’évènement.")
    if not specific and after_event_night(start, event) != start:
        raise ValueError("Ce départ tombe pendant le repos nocturne.")
    if not specific and end > event["ends_at"] - margin:
        raise ValueError("La fouille finirait dans la marge réservée avant la fin.")


def _first_available(items: list[dict], moved: dict, target: int, share: float, delay: float,
                     event: dict, margin: float, specific: bool) -> int:
    """Cherche un intervalle sans modifier les réservations des autres fouilles."""
    candidate = max(target, int(event["starts_at"]))
    duration = moved["hours"] * 3600 * share
    for other in items:
        if other is moved:
            continue
        if not specific:
            candidate = round(after_event_night(candidate, event))
        if round(candidate + duration + delay) <= other["start"]:
            break
        free = round(other["start"] + other["hours"] * 3600 * share + delay)
        candidate = max(candidate, free)
    if not specific:
        candidate = round(after_event_night(candidate, event))
    if candidate + duration > event["ends_at"] - (0 if specific else margin):
        raise ValueError("Aucun créneau disponible assez long avant la fin de l’évènement.")
    return candidate


def move(strategy: dict, event: dict, planet: str, index: int, start: int, target: int,
         reorder: bool, now: float, margin: float, specific: bool = False, first_available: bool = False) -> dict:
    """Déplace un bloc dans un intervalle libre ou le réordonne sur un autre bloc de la même ligne."""
    lane = next((ln for ln in strategy["lanes"] if (ln["planet"], ln["index"]) == (planet, index)), None)
    if lane is None:
        raise ValueError("place inconnue")
    items = [dict(it) for it in lane["items"]]
    starts = [it["start"] for it in items]
    if start not in starts or (reorder and target not in starts):
        raise ValueError("la frise a changé, rechargez-la")
    source = starts.index(start)
    share = _share(lane["mira"], strategy.get("cut"))
    delay = strategy.get("delay_s", 0)
    if reorder:
        moved = items.pop(source)
        if start == target or moved.get("launched") or start <= now or start < event["starts_at"]:
            raise ValueError("cette fouille ne peut pas être déplacée")
        anchor = next(it for it in items if it["start"] == target)
        first = items.index(anchor) + 1
        items.insert(first, moved)
        cursor = target + anchor["hours"] * 3600 * share + delay
        last = first
        for pos in range(first, len(items)):
            it = items[pos]
            if pos > first and it["start"] >= round(cursor):
                break
            if it.get("launched") or it["start"] <= now or it["start"] < event["starts_at"]:
                raise ValueError("ce déplacement toucherait une fouille partie ou la première vague")
            it["start"] = round(cursor if specific else after_event_night(cursor, event))
            cursor = it["start"] + it["hours"] * 3600 * share + delay
            last = pos
    else:
        if start < event["starts_at"]:
            raise ValueError("pour déplacer la première vague, réglez son heure d’arrivée")
        if items[source].get("launched") or start <= now:
            raise ValueError("cette fouille est déjà partie ou arrivée à son heure")
        moved = items[source]
        if first_available:
            target = _first_available(items, moved, target, share, delay, event, margin, specific)
        moved["start"] = target
        items.sort(key=lambda it: it["start"])
        first = last = items.index(moved)
    for pos in range(first, last + 1):
        it = items[pos]
        t = it["start"]
        end = t + it["hours"] * 3600 * share
        if t <= now:
            raise ValueError("cet horaire est passé")
        _check_window(t, end, event, margin, specific)
        if t < event["starts_at"]:
            raise ValueError("pour déplacer la première vague, réglez son heure d’arrivée")
        if pos and t < round(items[pos - 1]["start"] + items[pos - 1]["hours"] * 3600 * share + delay):
            raise ValueError("la fouille précédente occupe encore cette place")
        if pos + 1 < len(items) and round(end + delay) > items[pos + 1]["start"]:
            raise ValueError("la place est déjà réservée pour la fouille suivante")
    return {**strategy, "edited": True, "lanes": [{**ln, "items": items} if ln is lane else ln for ln in strategy["lanes"]]}


def chain_move(strategy: dict, event: dict, planet: str, index: int, start: int, position: int,
               now: float, margin: float, specific: bool) -> dict:
    """Insère dans l'ordre choisi puis recalcule la suite de la ligne depuis la première place touchée."""
    lane = next((ln for ln in strategy["lanes"] if (ln["planet"], ln["index"]) == (planet, index)), None)
    if lane is None:
        raise ValueError("Place inconnue.")
    items = [dict(it) for it in lane["items"]]
    source = next((i for i, it in enumerate(items) if it["start"] == start), None)
    if source is None or not 0 <= position < len(items):
        raise ValueError("La frise a changé. Rechargez-la.")
    first = min(source, position)
    original_start = items[first]["start"]
    if any(it.get("launched") or it["start"] <= now or it["start"] < event["starts_at"] for it in items[first:]):
        raise ValueError("Ce déplacement toucherait une fouille déjà partie ou la première vague.")
    items.insert(position, items.pop(source))
    share = _share(lane["mira"], strategy.get("cut"))
    delay = strategy.get("delay_s", 0)
    cursor = original_start
    if first:
        prev = items[first - 1]
        cursor = prev["start"] + prev["hours"] * 3600 * share + delay
    cursor = max(cursor, event["starts_at"], int(now) + 1)
    for it in items[first:]:
        it["start"] = round(cursor if specific else after_event_night(cursor, event))
        end = it["start"] + it["hours"] * 3600 * share
        _check_window(it["start"], end, event, margin, specific)
        cursor = end + delay
    updated = {**lane, "items": items, "follow_list": True}
    return {**strategy, "edited": True, "lanes": [updated if ln is lane else ln for ln in strategy["lanes"]]}


def change_item(strategy: dict, event: dict, planet: str, index: int, start: int, hours: int | None,
                now: float, margin: float, specific: bool = False) -> dict:
    """Modifie une seule place sans décaler les autres départs, y compris ceux déjà lancés."""
    lane = next((ln for ln in strategy["lanes"] if (ln["planet"], ln["index"]) == (planet, index)), None)
    if lane is None or start <= now + EARLY_SECONDS:
        raise ValueError("Choisissez une place et un départ encore à venir.")
    items = list(lane["items"])
    if hours is None:
        item = next((it for it in items if it["start"] == start), None)
        if item is None or item.get("launched"):
            raise ValueError("Cette fouille est partie ou a déjà été supprimée.")
        items.remove(item)
    else:
        share = _share(lane["mira"], strategy.get("cut"))
        end = start + (hours * 3600 * share) if hours in DURATIONS else None
        if end is None:
            raise ValueError("Choisissez 3, 6, 12 ou 24 heures.")
        if start < event["starts_at"]:
            if hours != 24 or abs(end - (strategy.get("arrival") or 0)) > 1:
                raise ValueError("Avant l’ouverture, seule la première vague à l’heure choisie peut partir.")
        _check_window(start, end, event, margin, specific)
        delay = strategy.get("delay_s", 0)
        for it in items:
            free = round(it["start"] + it["hours"] * 3600 * share + delay)
            if start < free and it["start"] < round(end + delay):
                raise ValueError("La place est occupée à cet horaire.")
        items.append({"start": start, "hours": hours, "launched": False})
        items.sort(key=lambda it: it["start"])
    updated = {**lane, "items": items, "follow_list": True}
    return {**strategy, "edited": True, "lanes": [updated if ln is lane else ln for ln in strategy["lanes"]]}


def next_item(strategy: dict | None, planet: str, index: int) -> dict | None:
    """Prochaine Fouille prévue (pas encore lancée) de cette place. None : aucune (règles habituelles)."""
    for lane in (strategy or {}).get("lanes", []):
        if lane["planet"] == planet and lane["index"] == index:
            return next((it for it in lane["items"] if not it.get("launched")), None)
    return None


def evaluate(event: dict, strategy: dict, now: float) -> dict:
    """Plan prévu de la stratégie (même forme que `simulate`) : frise, paliers atteints et heures."""
    starts, ends, cut = event.get("starts_at") or now, event["ends_at"], strategy.get("cut")
    counter = _Counter([g for g in event.get("goals") or [] if g["family"] in GOAL_FAMILIES], starts, ends)
    lanes = [[{"start": it["start"], "end": it["start"] + it["hours"] * 3600 * _share(ln["mira"], cut), "hours": it["hours"],
               "mira": ln["mira"], "launched": bool(it.get("launched"))} for it in ln["items"]] for ln in strategy["lanes"]]
    for it in sorted((it for lane in lanes for it in lane), key=lambda it: it["end"]):
        counter.finish(it["hours"], it["end"], it["mira"])
    done = max((r for r in counter.reached.values() if r), default=None) if all(counter.reached.values()) and counter.reached else None
    for lane in lanes:
        for it in lane:
            it["phase"] = "veille" if it["start"] < starts else ("heures" if done and it["start"] >= done else "objectifs")
    goals = [{"family": f, "goal": counter.goal[f], "reached": counter.reached[f], "targets": counter.targets[f],
              "tiers": counter.tiers[f]} for f in GOAL_FAMILIES if f in counter.goal]
    return {"lanes": lanes, "goals": goals, "hours": round(counter.hours), "keys": [
        {"planet": ln["planet"], "index": ln["index"], "mira": ln["mira"]} for ln in strategy["lanes"]]}


def schedule_from(strategy: dict, now: float) -> dict:
    """Planning de l'évènement tiré des départs prévus pas encore lancés : une plage de 10 min avant à 20 min après chaque
    départ (plages qui se touchent fusionnées), jour par jour. Format du planning général, coché, sans décalage aléatoire."""
    spans = sorted((it["start"] - WAKE_BEFORE_SECONDS, it["start"] + WAKE_AFTER_SECONDS)
                   for ln in strategy["lanes"] for it in ln["items"] if not it.get("launched") and it["start"] + WAKE_AFTER_SECONDS > now)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    days: dict[str, list] = {d: [] for d in DAYS}
    for a, b in merged:
        start, end = datetime.fromtimestamp(a, TIMEZONE), datetime.fromtimestamp(min(b, a + 23 * 3600), TIMEZONE)
        start = start.replace(minute=start.minute - start.minute % 15, second=0, microsecond=0)  # au quart d'heure (grille)
        end = _ceil_quarter(end)
        days[DAYS[start.weekday()]].append({"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M")})
    return {"enabled": True, "days": _merge_days(days), "offset_min": 0, "offset_max": 0}


def _ceil_quarter(moment: datetime) -> datetime:
    extra = (-moment.minute) % 15
    up = moment.replace(second=0, microsecond=0) + timedelta(minutes=extra)
    return up if extra or moment.second == 0 else up + timedelta(minutes=15)


def _merge_days(days: dict[str, list]) -> dict[str, list]:
    """Plages d'un même jour fusionnées ; au plus 10 par jour (limite du planning) : les plus proches sont réunies."""
    out = {}
    for day, spans in days.items():
        spans = _coalesce(sorted({(s["start"], s["end"]) for s in spans}))
        while len(spans) > 10:
            gaps = [(_minutes(spans[i + 1][0]) - _minutes(spans[i][1]), i) for i in range(len(spans) - 1)]
            _, i = min(gaps)
            spans[i:i + 2] = [(spans[i][0], spans[i + 1][1])]
        out[day] = [{"start": a, "end": b} for a, b in spans if a != b]
    return out


def _coalesce(spans: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Plages qui se touchent ou se chevauchent réunies (une plage qui passe minuit reste telle quelle, en dernier)."""
    out: list[tuple[str, str]] = []
    for a, b in spans:
        if out and _minutes(out[-1][1]) > _minutes(out[-1][0]) and _minutes(a) <= _minutes(out[-1][1]):
            end = b if _minutes(b) < _minutes(a) or _minutes(b) > _minutes(out[-1][1]) else out[-1][1]
            out[-1] = (out[-1][0], end)
        else:
            out.append((a, b))
    return out


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)

"""Fouilles : « Relancer ensemble » (GRAZI-254).

Avant, chaque Fouille repartait seule, à sa fin + un délai tiré au hasard : les écarts s'ajoutaient à chaque tour et les Fouilles
finissaient à des heures très différentes. Maintenant les Fouilles de même durée réglée forment un groupe : le groupe part d'un
seul passage et la place d'une Fouille qui finit tôt attend la fin des autres.

Mira Venn réduit la durée d'une Fouille (relevé du 13/12/2026 sur Kael : niveau 6, « Réduction de la durée de mission −3,0 % »,
une Fouille de 12 h finit en 11 h 38). Pour qu'elle arrive en même temps que les autres, son départ est retardé de
durée × réduction. Le bot ne devine pas la réduction : il la mesure sur sa première Fouille avec Mira (heure de fin lue dans
« Missions en cours » contre l'heure du lancement) et la garde avec les réglages.

Fonctions pures, sans accès au jeu.
"""

from __future__ import annotations

JOIN_SHARE = 0.1  # une Fouille libre peut encore rejoindre un départ groupé commencé depuis moins de 10 % de sa durée…
JOIN_MIN_SECONDS, JOIN_MAX_SECONDS = 10 * 60, 45 * 60  # … mais au moins 10 min (le temps de tout lancer) et au plus 45 min
MAX_CUT = 0.6  # réduction mesurée au-delà de laquelle la lecture est jugée incohérente et ignorée
GO, WAIT, DEFER = "go", "wait", "defer"


def join_window(duration_hours: int) -> float:
    """Retard maximal (secondes) avec lequel une Fouille peut rejoindre un départ groupé. Une retardataire décale tout le groupe de son
    retard au tour suivant (vu sur Kael le 13/12/2026 : 40 min de retard sur des Fouilles de 3 h = 40 min d'attente pour toutes)."""
    return max(JOIN_MIN_SECONDS, min(JOIN_MAX_SECONDS, duration_hours * 3600 * JOIN_SHARE))


def group_of(slot: dict, wanted: list[dict]) -> list[dict]:
    """Fouilles réglées de même durée que `slot` (le groupe qui part ensemble). Des durées différentes = horaires voulus différents."""
    return [w for w in wanted if w["duration"] == slot["duration"]]


def cycle_start(entry: dict) -> float:
    """Heure du début du départ groupé d'une Fouille suivie. Sans cette heure (suivi ancien, Fouille lancée à la main) : début estimé."""
    return entry["cycle"] if isinstance(entry.get("cycle"), (int, float)) else entry["end"] - entry["duration"] * 3600


def members_of(slot: dict, wanted: list[dict], tracked: list[dict]) -> list[dict]:
    """Fouilles suivies des AUTRES Fouilles du groupe de `slot` (en cours, ou terminées mais pas encore relançables)."""
    keys = {(w["planet"], w["index"]) for w in group_of(slot, wanted)} - {(slot["planet"], slot["index"])}
    return [t for t in tracked if (t["planet"], t.get("slot")) in keys]


def decide(slot: dict, wanted: list[dict], tracked: list[dict], now: float, cut: float | None, enabled: bool = True) -> tuple[str, float | None]:
    """Que faire d'une Fouille libre : (GO, None) la lancer ; (WAIT, heure) attendre le prochain départ groupé (heure où les autres
    seront relançables) ; (DEFER, heure) la lancer plus tard pour qu'elle arrive avec les autres (Mira, réduction connue)."""
    if not enabled or len(group_of(slot, wanted)) < 2:
        return GO, None
    others = members_of(slot, wanted, tracked)
    if not others:
        return GO, None  # personne ne tourne : un nouveau départ groupé commence avec cette Fouille
    cycle = min(cycle_start(t) for t in others)
    gain = slot["duration"] * 3600 * cut if slot["mira"] and cut else 0.0
    if now > cycle + join_window(slot["duration"]) + gain:
        return WAIT, max(t["ready"] for t in others)  # le départ groupé est passé : la place attend le suivant
    if now < cycle + gain:
        return DEFER, cycle + gain
    return GO, None


def new_cycle(slot: dict, wanted: list[dict], tracked: list[dict], now: float) -> float:
    """Début du départ groupé auquel appartient une Fouille qui part maintenant : celui des autres, sinon maintenant."""
    others = members_of(slot, wanted, tracked)
    return min(cycle_start(t) for t in others) if others else now


def late_mira(wanted: list[dict], cut: float | None, enabled: bool) -> list[dict]:
    """Fouilles avec Mira qui partent en dernier (réduction connue, groupe d'au moins deux Fouilles) pour être retardées."""
    if not enabled or not cut:
        return []
    return [w for w in wanted if w["mira"] and len(group_of(w, wanted)) > 1]


def serving_order(wanted: list[dict], cut: float | None, enabled: bool) -> list[dict]:
    """Ordre des lancements : les Fouilles avec Mira passent en dernier quand sa réduction est connue (elles partent après les
    autres du groupe). Ordre inchangé sinon. Le tri est stable : les autres gardent leur ordre réglé.
    Comme elle passe après les autres, son emplacement est réservé (voir `site_reserve`)."""
    late = {(w["planet"], w["index"]) for w in late_mira(wanted, cut, enabled)}
    return sorted(wanted, key=lambda w: (w["planet"], w["index"]) in late)


def site_reserve(wanted: list[dict], tracked: list[dict], cut: float | None, enabled: bool) -> dict[str, int]:
    """Emplacements à laisser à Mira, par planète : sans cela, une autre Fouille de la planète prend l'emplacement le plus proche
    pendant que Mira attend son heure, et Mira reste sans emplacement (vu sur Kael le 13/12/2026 : Colonie 2 n'en a qu'un)."""
    taken = {(t["planet"], t.get("slot")) for t in tracked}
    out: dict[str, int] = {}
    for w in late_mira(wanted, cut, enabled):
        if (w["planet"], w["index"]) not in taken:
            out[w["planet"]] = out.get(w["planet"], 0) + 1
    return out


def next_wake(wanted: list[dict], tracked: list[dict], now: float, cut: float | None, enabled: bool) -> float | None:
    """Prochaine heure où une Fouille libre retardée (Mira) peut partir. None : aucune."""
    taken = {(t["planet"], t.get("slot")) for t in tracked}
    wakes = []
    for w in wanted:
        if (w["planet"], w["index"]) in taken:
            continue
        verdict, at = decide(w, wanted, tracked, now, cut, enabled)
        if verdict == DEFER and at is not None and at > now:
            wakes.append(at)
    return min(wakes) if wakes else None


def measure_cut(tracked: list[dict], missions: list[dict], now: float) -> tuple[list[dict], float | None]:
    """Réduction de durée de Mira lue sur une Fouille avec Mira en cours : 1 − (fin lue − heure du lancement) ÷ durée lancée.
    Chaque Fouille n'est mesurée qu'une fois (`measured`). Renvoie (suivi mis à jour, dernière réduction mesurée ou None)."""
    out, cut = [], None
    for entry in tracked:
        mission = next((m for m in missions if m["origin"] == entry["planet"] and m["site"] == entry["site"]), None)
        launched = entry.get("launched_at")
        if not entry.get("hero") or entry.get("measured") or mission is None or mission["left"] is None or not isinstance(launched, (int, float)):
            out.append(entry)
            continue
        ratio = 1 - (now + mission["left"] - launched) / (entry["duration"] * 3600)
        if 0 <= ratio <= MAX_CUT:
            cut = round(ratio, 4)
        out.append({**entry, "measured": True})
    return out, cut

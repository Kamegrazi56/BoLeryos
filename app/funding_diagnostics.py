"""Explique un refus avec les valeurs du calcul, sans relire le jeu."""

from collections import Counter
from math import ceil, comb

from .fleet_funding import MAX_GROUPS, Offer, _allocate


def quantities(values: dict) -> str:
    return ", ".join(f"{n} {key}" for key, n in values.items() if n) or "0"


def _limits(offers: dict[str, Offer], free: dict[str, Counter], need: Counter, slots: int) -> list[str]:
    reasons = []
    if not slots:
        reasons.append("aucune place de mission libre")
    for key, required in need.items():
        stock = sum(row[key] for row in free.values())
        held = sum(offer.stocks[key] - free[name][key] for name, offer in offers.items())
        usable = sum(min(free[name][key], offer.total_capacity) for name, offer in offers.items())
        if stock < required:
            reasons.append(f"{key} disponible {stock}/{required}, manque {required - stock}, réserve locale {held}")
        if usable < min(required, stock):
            reasons.append(f"{key} transportable au maximum {usable}/{required} avec les soutes sur place")
    room = sum(o.total_capacity for o in offers.values())
    if room < sum(need.values()):
        reasons.append(f"soute totale {room}/{sum(need.values())}")
    if not reasons:
        full = _allocate(tuple(offers), offers, free, need)
        if not full:
            reasons.append("répartition incompatible des stocks et des soutes entre les donneuses")
        elif len(full) > slots:
            useful = sorted((min(o.total_capacity, sum((free[n] & need).values())) for n, o in offers.items()), reverse=True)
            count = sum(n > 0 for n in useful)
            if sum(useful[:slots]) >= sum(need.values()) and comb(count, slots) > MAX_GROUPS:
                reasons.append(f"limite de recherche atteinte, aucune combinaison trouvée dans les {MAX_GROUPS} examinées")
            else:
                reasons.append(f"places de mission insuffisantes ({slots} disponibles)")
    return reasons


def refusal(offers: dict[str, Offer], free: dict[str, Counter], missing: dict, slots: int,
            *, details: dict | None = None) -> str:
    need = Counter({r: ceil(v) for r, v in missing.items() if v > 0})
    reasons = _limits(offers, free, need, slots)
    if details is not None:
        details.update(need=dict(need), slots=slots, reasons=reasons,
                       donors=[{"name": name, "capacity": offer.capacity, "available": dict(free[name]),
                                "reserved": dict(offer.stocks - free[name])} for name, offer in offers.items()])
    rows = []
    for name, offer in offers.items():
        held = offer.stocks - free[name]
        rows.append(f"{name} disponible {quantities(free[name])}, réservé {quantities(held)}, soute {offer.capacity} × {offer.trips} voyage(s)")
    cause = " ; ".join(reasons) or "cause indéterminée"
    return f"{cause}. Besoin {quantities(need)}, {slots} place(s) libres. " + " ; ".join(rows)

"""Plan de ravitaillement des constructions. Aucun clic dans ce module."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, replace
from itertools import combinations, islice
from math import ceil

from .transports import RESOURCES, with_margin

MAX_GROUPS = 4096


@dataclass
class Offer:
    stocks: Counter[str]
    reserve: Counter[str]
    capacity: int
    # Une planète qui ne peut encore rien payer peut partager son budget en dernier recours.
    flexible: bool = False
    trips: int = 1

    @property
    def total_capacity(self) -> int:
        return self.capacity * self.trips

    def available(self, share: bool) -> Counter[str]:
        return +self.stocks if share and self.flexible else self.stocks - self.reserve


def _fill(edges: dict, source: int, sink: int) -> None:
    """Chemins augmentants. Une soute polyvalente peut libérer la place d'une ressource rare."""
    while True:
        parent = {source: source}
        queue = deque([source])
        while queue and sink not in parent:
            node = queue.popleft()
            for other, room in edges[node].items():
                if room > 0 and other not in parent:
                    parent[other] = node
                    queue.append(other)
        if sink not in parent:
            return
        path = []
        node = sink
        while node != source:
            path.append((parent[node], node))
            node = parent[node]
        volume = min(edges[a][b] for a, b in path)
        for a, b in path:
            edges[a][b] -= volume
            edges[b][a] += volume


def _allocate(names: tuple[str, ...], offers: dict[str, Offer], free: dict[str, Counter],
              need: Counter) -> dict[str, Counter]:
    # Les indices des donneuses ne peuvent pas se confondre avec les noms des ressources.
    start, end = -1, -2
    edges = {start: Counter(), end: Counter()}
    for key in need:
        edges[key] = Counter({end: need[key]})
    for i, name in enumerate(names):
        edges[start][i] = offers[name].total_capacity
        edges[i] = free[name] & need
    _fill(edges, start, end)
    if edges[end] != need:
        return {}
    result = {}
    for i, name in enumerate(names):
        cargo = Counter({key: edges[key][i] for key in need if edges[key][i]})
        if cargo:
            result[name] = cargo
    return result


def _choose(offers: dict[str, Offer], free: dict[str, Counter], need: Counter,
            slots: int) -> dict[str, Counter]:
    useful = {n: min(o.total_capacity, sum((free[n] & need).values())) for n, o in offers.items()}
    names = tuple(sorted((n for n in useful if useful[n]), key=useful.get, reverse=True))
    if slots <= 0 or sum(useful[n] for n in names[:slots]) < sum(need.values()):
        return {}
    full = _allocate(names, offers, free, need)
    if len(full) <= slots:
        return full
    # Une autre combinaison peut suffire avec moins de missions disponibles.
    # Budget borné pour les grandes listes (jusqu’à 50 donneuses). En cas de doute, aucun vol.
    for group in islice(combinations(names, slots), MAX_GROUPS):
        if sum(useful[n] for n in group) >= sum(need.values()):
            plan = _allocate(group, offers, free, need)
            if plan:
                return plan
    return {}


def plan(offers: dict[str, Offer], missing: dict[str, float], margin: float, slots: int,
         *, available: dict[str, Counter] | None = None, exact: bool = False) -> dict[str, Counter]:
    """La marge et le correctif d'affichage restent facultatifs, sans vol supplémentaire."""
    need = Counter({r: ceil(v) for r, v in missing.items() if v > 0})
    free = {name: offer.available(False) for name, offer in offers.items()}
    single = {n: replace(o, trips=1) for n, o in offers.items()} if any(o.trips > 1 for o in offers.values()) else {}
    for share in (False, True):
        if share:
            # Avant de mutualiser les budgets incomplets, préserver les chantiers
            # qu'un autre surplus permet déjà de terminer.
            surplus = free.copy()
            for name, offer in offers.items():
                if offer.flexible and not _choose(offers, surplus, offer.reserve - offer.stocks, slots):
                    free[name] = offer.available(True)
        # Éviter un aller-retour si les soutes à quai suffisent ensemble.
        result = (single and _choose(single, free, need, slots)) or _choose(offers, free, need, slots)
        if not result:
            continue
        extra = Counter() if exact else Counter(with_margin(missing, margin)) - need
        for name, cargo in result.items():
            # Seul le premier chargement part. Le prochain passage relira les stocks.
            room = offers[name].capacity
            for key, amount in list(cargo.items()):
                if not room:
                    del cargo[key]
                    continue
                cargo[key] = min(room, amount)
                room -= cargo[key]
            surplus = offers[name].available(False) - cargo
            for key in RESOURCES:
                qty = min(room, surplus[key], extra[key])
                if qty:
                    cargo[key] += qty
                    room -= qty
                    extra[key] -= qty
        return result
    if available is not None:
        available.update(free)
    return {}

"""Contrôles du calcul avant le premier départ, sans accès au navigateur."""

from collections import Counter
from random import Random

from app.fleet_funding import Offer, plan
from app.transports import RESOURCES


def test_reassign_flexible_hold_to_the_rare_resource() -> None:
    offers = {
        "A": Offer(Counter(Fer=50, Cristal=50), Counter(), 50),
        "B": Offer(Counter(Fer=50), Counter(), 50),
    }
    need = {"Fer": 50, "Cristal": 50}
    assert not plan(offers, need, 0, 1)
    assert plan(offers, need, 0, 2) == {"A": {"Cristal": 50}, "B": {"Fer": 50}}
    offers["B"].capacity -= 1
    assert not plan(offers, need, 0, 2)


def test_margin_uses_only_spare_cargo_and_stock() -> None:
    offers = {"A": Offer(Counter(Fer=300, Cristal=50), Counter(Fer=180, Cristal=20), 135)}
    assert plan(offers, {"Fer": 99.1, "Cristal": 10}, 50, 1) == {"A": {"Fer": 120, "Cristal": 15}}
    assert not plan(offers, {"Fer": 120.1}, 0, 1)


def test_prefer_financing_a_nearly_ready_donor() -> None:
    offers = {
        "A": Offer(Counter(Fer=900), Counter(Fer=1000), 1000, flexible=True),
        "B": Offer(Counter(Fer=1100), Counter(Fer=1000), 1000),
    }
    assert not plan(offers, {"Fer": 500}, 0, 2)
    offers["B"].stocks["Fer"] = 1000
    assert plan(offers, {"Fer": 500}, 0, 2) == {"A": {"Fer": 500}}


def test_thousand_distributions() -> None:
    rng = Random(364)
    for trial in range(1000):
        need = {key: rng.randint(1, 10)*10**9 for key in RESOURCES}
        offers = {}
        total = Counter()
        for i in range(12):
            reserve = Counter({key: rng.randint(10, 30)*10**9 for key in RESOURCES})
            extra = Counter({key: rng.randint(0, 3)*10**9 for key in RESOURCES})
            if trial % 2:
                extra[RESOURCES[trial % 3]] = 0
            offers[str(i)] = Offer(reserve + extra, reserve, 10**10)
            total.update(extra)
        result = plan(offers, need, trial % 51, 12)
        assert bool(result) == all(total[r] >= need[r] for r in RESOURCES)
        if result:
            assert not Counter(need) - sum(result.values(), Counter())
        for name, cargo in result.items():
            assert sum(cargo.values()) <= offers[name].capacity
            assert not cargo - offers[name].available(False)


def test_last_departure_cannot_shorten_first_flight() -> None:
    """Le convoi qui part le premier peut être celui qui arrive le dernier."""
    from types import SimpleNamespace
    from app import transporter

    bot = SimpleNamespace(explorations=None, _settings=SimpleNamespace(data_dir=None), log=lambda *a, **k: None)
    transport = transporter.TransportPass(bot)
    transport._travel = 3600
    transport._reserve_flight("A", "B", ("mine-de-fer", 41))
    first = transport.arrival("B")
    transport._travel = 60
    transport._reserve_flight("C", "B", ("mine-de-fer", 41))
    assert first and transport.arrival("B") == first
    assert transport.cooling("B")

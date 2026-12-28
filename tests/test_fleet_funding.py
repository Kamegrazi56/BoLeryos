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


def test_repeated_trips_only_multiply_hold_not_stocks_or_reserves() -> None:
    offer = Offer(Counter(Fer=30), Counter(Fer=5), 10, trips=3)
    assert not plan({"A": offer}, {"Fer": 26}, 0, 1)
    assert plan({"A": offer}, {"Fer": 25}, 0, 1) == {"A": {"Fer": 10}}
    offer.trips = 2
    assert not plan({"A": offer}, {"Fer": 25}, 0, 1)
    assert not plan({"A": offer}, {"Fer": 20}, 0, 0)


def test_separate_limits_for_two_donors() -> None:
    offers = {"A": Offer(Counter(Fer=80), Counter(), 10, trips=2),
              "B": Offer(Counter(Cristal=80), Counter(), 10, trips=2)}
    assert plan(offers, {"Fer": 20, "Cristal": 20}, 0, 2) == {"A": {"Fer": 10}, "B": {"Cristal": 10}}
    assert not plan(offers, {"Fer": 21, "Cristal": 10}, 0, 2)


def test_departures_survive_restart_until_release(tmp_path) -> None:
    from app.transport_trips import Trips

    trips = Trips(tmp_path)
    trips.reserve("C", "A", ("mine-de-fer", 41), 50, 30)
    trips = Trips(tmp_path)
    assert trips.remaining("C", "A", 3) == 2 and trips.returning("C", "A")
    assert trips.remaining("C", "B", 3) == trips.remaining("D", "A", 3) == 3
    assert trips.bookings["C"] == ("mine-de-fer", 41)
    trips.release("C")
    assert Trips(tmp_path).remaining("C", "A", 3) == 3


def test_use_available_ships_before_waiting_for_a_return() -> None:
    offers = {name: Offer(Counter(Fer=30), Counter(), 10, trips=3) for name in ("A", "B")}
    assert plan(offers, {"Fer": 20}, 0, 2) == {"A": {"Fer": 10}, "B": {"Fer": 10}}


def test_migration_keeps_departures_only_on_original_instance(tmp_path) -> None:
    from app.instances import instance_dir, migrate_legacy
    from app.transport_trips import Trips

    Trips(tmp_path).reserve("C", "A", ("mine-de-fer", 41), 50, 30)
    assert migrate_legacy(str(tmp_path), "origine") == ["transport-trips.json"]
    assert Trips(instance_dir(str(tmp_path), "origine")).remaining("C", "A", 2) == 1
    assert Trips(instance_dir(str(tmp_path), "autre")).remaining("C", "A", 2) == 2


def test_three_loads_with_a_restart_between_trips(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace
    from app import transport_trips

    now = 1000
    monkeypatch.setattr(transport_trips, "time", SimpleNamespace(time=lambda: now))
    donor = Offer(Counter(Fer=25_000), Counter(), 10_000, trips=2)
    missing = Counter(Fer=25_000)
    assert not plan({"A": donor}, missing, 0, 1)
    for expected in (10_000, 10_000, 5_000):
        trips = transport_trips.Trips(tmp_path)
        assert not trips.returning("C", "A")
        donor.trips = trips.remaining("C", "A", 3)
        cargo = plan({"A": donor}, missing, 0, 1)["A"]
        assert cargo == {"Fer": expected}
        trips.reserve("C", "A", ("mine-de-fer", 41), 50, 30)
        donor.stocks -= cargo
        now += 50
        missing -= cargo
        assert transport_trips.Trips(tmp_path).returning("C", "A")
        now += 30
    assert not missing and not donor.stocks
    assert transport_trips.Trips(tmp_path).remaining("C", "A", 3) == 0

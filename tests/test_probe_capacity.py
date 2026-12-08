"""Garde-fou de stock du sondage des Errants (GRAZI-211) : calcul des lancements permis et lecture du stock / des places libres."""

import asyncio

import pytest

from app import probe_capacity
from app.planets import GameUiError
from app.probe_capacity import ProbeCapacity, room_for_batch, usable


@pytest.mark.parametrize(("stock", "used", "count", "expected"), [
    (None, 0, 100, 100),  # stock illisible : pas de borne
    (5, 0, 100, 5), (5, 3, 100, 2), (5, 5, 100, 0), (5, 9, 100, 0),  # jamais de nombre négatif
    (500, 0, 100, 100), (500, 90, 100, 10),
])
def test_launches_are_bounded_by_the_stock_and_the_requested_count(stock, used, count, expected):
    assert usable(stock, used, count) == expected


@pytest.mark.parametrize(("room", "expected"), [(None, 10), (0, 0), (3, 3), (10, 10), (25, 10)])
def test_a_lot_of_sondes_never_exceeds_the_free_places(room, expected):
    assert room_for_batch(room, 10) == expected


class _Slots:
    def __init__(self, reserve: int) -> None:
        self._reserve = reserve

    def get(self) -> dict:
        return {"reserve": self._reserve}


class _Page:
    def __init__(self, rows: list[dict], counter: list[int] | None) -> None:
        self.rows, self.counter = rows, counter

    async def evaluate(self, js, *_):
        return self.counter if js is probe_capacity.MISSIONS_COUNT_JS else self.rows


def _reader(rows, counter, reserve=0):
    class Reader(ProbeCapacity):
        def __init__(self) -> None:
            self.page = _Page(rows, counter)
            self.bot = type("Bot", (), {"slots": _Slots(reserve), "log": lambda *_a, **_k: None})()
            self.visited: list[str] = []

        async def _goto(self, path):
            self.visited.append(path)

        async def _select_planet(self, name):
            self.visited.append(f"planète {name}")

        async def _settle(self, planet):
            return None

        async def _guard(self):
            return None

    return Reader()


ROWS = [{"name": "Grand Transporteur", "available": "5"}, {"name": "Sonde Spatiale", "available": "1 250"},
        {"name": "Drone Terrestre", "available": "42"}]


def test_the_stock_and_the_free_places_are_read_for_the_unit_of_the_method():
    reader = _reader(ROWS, [12, 29], reserve=2)
    assert asyncio.run(reader._read_capacity("Colonie 4", "pilier")) == {"stock": 42, "room": 15}  # 29 − 12 − 2 gardées libres
    assert asyncio.run(reader._read_capacity("Colonie 4", "sonde")) == {"stock": 1250, "room": 15}
    assert reader.visited[:2] == ["operations?method=PILLARS&mission=TRANSPORT", "planète Colonie 4"]


def test_a_missing_unit_or_counter_gives_none_not_zero():
    reader = _reader([{"name": "Grand Transporteur", "available": "5"}], None)
    assert asyncio.run(reader._read_capacity("Colonie 4", "pilier")) == {"stock": None, "room": None}


def test_places_never_go_below_zero():
    assert asyncio.run(_reader(ROWS, [29, 29], reserve=3)._read_capacity("C", "sonde"))["room"] == 0


def test_the_unit_rows_never_showing_is_an_error(monkeypatch):
    monkeypatch.setattr(probe_capacity, "PAGE_WAIT_SECONDS", 0.3)
    with pytest.raises(GameUiError, match="Opérations › Piliers"):
        asyncio.run(_reader([], [1, 2])._read_capacity("C", "pilier"))


def test_waiting_for_a_free_place_gives_up_with_a_clear_message(monkeypatch):
    monkeypatch.setattr(probe_capacity, "ROOM_WAIT_SECONDS", 0)
    with pytest.raises(GameUiError, match="plus de place de mission libre"):
        asyncio.run(_reader(ROWS, [29, 29])._wait_for_room("C", "sonde"))
    free = asyncio.run(_reader(ROWS, [20, 29])._wait_for_room("C", "sonde"))
    assert free["room"] == 9

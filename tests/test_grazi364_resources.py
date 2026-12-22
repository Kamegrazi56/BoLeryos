"""Treize colonies. Seuls les contrôles et les livraisons simulées utilisent les données du faux jeu."""
from collections import Counter
from copy import deepcopy

import pytest

from tests import mock_game
from tests.test_grazi364 import A, B, C, NAMES, _run, arrived, snapshot, start_game
from tests.test_transport import _bot, _built, _transports

KEYS = ("Fer", "Cristal", "Éther")
U = 900_000_000
J, K, L, M = NAMES[-4:]


def amounts(*values: int) -> dict[str, int]:
    return {k: v * U for k, v in zip(KEYS, values, strict=True) if v}


def empire(shortage: bool) -> dict:
    state = mock_game.initial_state()
    model = state["planets"][0]
    state["planets"] = []
    changes = {A: (-6, -4, -2), B: (-3, -2, -1), C: (-1, -1, -1),
               J: (1, 1, 0 if shortage else 1), K: (6, 0, 0), L: (0, 4, 2), M: (3, 2, 1)}
    for i, name in enumerate(NAMES):
        p = deepcopy(model)
        p.update(name=name, coords=f"M69 38 {i+1:02}")
        costs = amounts(20+i, 12, 8)
        p["buildings"][0]["costs"] = costs
        p["stocks"] = dict(Counter(costs) + Counter(amounts(*changes.get(name, (0, 0, 0)))))
        state["planets"].append(p)
    return state


def deliver(client, game, flights: list[dict], pending: set[str]) -> None:
    bot = _bot(client)
    for i, p in enumerate(snapshot(game)["planets"]):
        received = Counter()
        for flight in flights:
            if flight["target"] == p["name"]:
                received.update(flight["cargo"])
        if received:
            game.set_stocks(i, **dict(Counter(p["stocks"]) + received))
            if p["name"] not in pending:
                arrived(client, p["name"])
    client.portal.call(bot._page.goto, game.url + "/game/asterion/buildings")


def balance(game, initial: dict, airborne: list[dict]) -> None:
    expected, actual = Counter(), Counter()
    for before, after in zip(initial["planets"], snapshot(game)["planets"], strict=True):
        expected.update(before["stocks"])
        actual.update(after["stocks"])
        if after["busy"]:
            actual.update(before["buildings"][0]["costs"])
    for f in airborne:
        actual.update(f["cargo"])
    assert actual == expected


@pytest.mark.parametrize("shortage", [False, True], ids=["suffisant", "penurie"])
def test_empire(game_client, game, monkeypatch, shortage: bool) -> None:
    state = empire(shortage)
    start_game(game_client, game, monkeypatch, state, [p["buildings"][0]["costs"] for p in state["planets"]])
    _run(game_client)
    flights = _transports(game)
    expected = [(K, A, amounts(6, 0, 0)), (L, A, amounts(0, 4, 2)), (M, B, amounts(3, 2, 1))]
    if not shortage:
        expected.append((J, C, amounts(1, 1, 1)))
    assert [(f["planet"], f["target"], f["cargo"]) for f in flights] == expected
    assert sorted(b[0] for b in _built(game)) == NAMES[3:]
    balance(game, state, flights)
    # A reçoit son fer avant son cristal et son éther.
    deliver(game_client, game, flights[:1] + flights[2:], {A})
    _run(game_client)
    assert sorted(b[0] for b in _built(game)) == sorted(set(NAMES) - ({A, C} if shortage else {A}))
    balance(game, state, flights[1:2])
    deliver(game_client, game, flights[1:2], set())
    _run(game_client)
    assert sorted(b[0] for b in _built(game)) == sorted(set(NAMES) - ({C} if shortage else set()))
    assert _transports(game) == flights
    balance(game, state, [])
    game.complete()
    for p in snapshot(game)["planets"]:
        assert p["buildings"][0]["level"] == (40 if shortage and p["name"] == C else 41)

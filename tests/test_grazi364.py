"""Ravitaillement par le bot sur treize colonies du faux jeu. Une unité vaut 100 000 Fer."""
from copy import deepcopy

import httpx

from tests import mock_game
from tests.test_transport import TESTO, _bot, _built, _set, _transports

U = 100_000
NAMES = [f"Colonie-{letter}" for letter in "ABCDEFGHIJKLM"]
A, B, C = NAMES[:3]


def _run(client) -> str:
    """Comme le planificateur, garder la page pour soi pendant tout le passage."""
    bot = _bot(client)

    async def run() -> str:
        async with bot.work:
            return await bot.builder.run_pass()

    result = client.portal.call(run)
    assert "arrêté" not in result and "interrompu" not in result, result
    return result


def prepare(client, game, monkeypatch, stocks: list[int], costs: list[int]) -> None:
    state = mock_game.initial_state()
    model = state["planets"][0]
    state["planets"] = []
    for i, name in enumerate(NAMES):
        planet = deepcopy(model)
        planet.update(name=name, coords=f"M69 38 {i+1:02}")
        planet["stocks"]["Fer"] = stocks[i] * U
        planet["stocks"]["Cristal"] = (i+1)*1_000_000
        planet["buildings"][0]["costs"] = {"Fer": costs[i] * U}
        state["planets"].append(planet)
    start_game(client, game, monkeypatch, state, costs)


def start_game(client, game, monkeypatch, state: dict, costs: list) -> None:
    monkeypatch.setattr(mock_game, "initial_state", lambda: deepcopy(state))
    game.reset()
    # Le relevé automatique des quêtes ouvrirait une autre page après une minute.
    client.portal.call(_bot(client).quest_pass.shutdown)
    client.portal.call(_bot(client)._page.set_viewport_size, {"width": 1600, "height": 1500})
    client.portal.call(_bot(client)._page.reload)
    scan = client.post("/api/planets/scan").json()
    assert len(scan["planets"]) == 13, scan
    _set(client, donors=NAMES, method="FLEET", ships=[TESTO])
    assert _bot(client).transports.get()["donors"] == NAMES
    queue = [{"building": "mine-de-fer", "level": 41, "planet": n}
             for n, cost in zip(NAMES, costs) if cost]
    assert client.put("/api/constructions", json={"planets": NAMES, "queue": queue}).status_code == 200


def flights(game) -> list[tuple[str, str, int]]:
    return [(t["planet"], t["target"], t["cargo"]["Fer"]) for t in _transports(game)]


def snapshot(game) -> dict:
    response = httpx.get(game.url + "/api/state")
    response.raise_for_status()
    return response.json()


def arrived(client, name: str) -> None:
    bot = _bot(client)
    bot.transporter._until.pop(name, None)
    bot.transporter._arrivals.pop(name, None)
    bot.builder._states.pop(name, None)


def deliver(client, game) -> None:
    """Le faux jeu débite le départ mais ne simule pas la fin du vol."""
    bot = _bot(client)
    for i, p in enumerate(snapshot(game)["planets"]):
        cargo = sum(q for _, to, q in flights(game) if to == p["name"])
        if cargo:
            game.set_stocks(i, Fer=p["stocks"]["Fer"] + cargo)
            arrived(client, p["name"])
    client.portal.call(bot._page.goto, game.url + "/game/asterion/buildings")


def test_user(game_client, game, monkeypatch) -> None:
    prepare(game_client, game, monkeypatch, [1000, 600, 100]+[0]*10, [0, 1200, 700]+[0]*10)
    _run(game_client)
    assert flights(game) == [(A, B, 600*U + 1000)]
    deliver(game_client, game)
    result = _run(game_client)
    assert [b[0] for b in _built(game)] == [B], result
    assert flights(game) == [(A, B, 600*U + 1000)]


def test_thirteen(game_client, game, monkeypatch) -> None:
    """A a besoin de deux donneuses, B manque de 500 et C peut encore recevoir 100."""
    stocks = [400, 500, 900] + [1000]*7 + [1100, 1200, 1400]
    prepare(game_client, game, monkeypatch, stocks, [1000]*13)
    result = _run(game_client)
    expected = [(NAMES[12], A, 400*U), (NAMES[11], A, 200*U), (NAMES[10], C, 100*U)]
    assert flights(game) == expected, result
    assert {b[0] for b in _built(game)} == set(NAMES[3:]), result
    deliver(game_client, game)
    result = _run(game_client)
    assert sorted(b[0] for b in _built(game)) == sorted(set(NAMES)-{B}), result
    assert flights(game) == expected
    assert sum(p["stocks"]["Fer"] for p in snapshot(game)["planets"]) == 500*U


def test_shortage(game_client, game, monkeypatch) -> None:
    """Treize demi-budgets. La réserve systématique immobiliserait tout le Fer."""
    prepare(game_client, game, monkeypatch, [500]*13, [1000]*13)
    result = _run(game_client)
    assert len(flights(game)) == 6, result
    assert not _built(game)
    assert not ({f[0] for f in flights(game)} & {f[1] for f in flights(game)})
    deliver(game_client, game)
    result = _run(game_client)
    assert len(_built(game)) == 6, result
    assert len(flights(game)) == 6
    assert sum(p["stocks"]["Fer"] for p in snapshot(game)["planets"]) == 500*U

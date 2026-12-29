"""Lecture directe des mines et départs sur le faux jeu."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app import mining_sectors
from app.mining_sectors import SectorReader, scope_of
from app.minings import MiningStore
from app.planets import GameUiError
from tests.test_miner import EGIDE, _bot, _run, _scan, _sent, _set

HOME = "M69 38 06"
NEAR = "M68 18 22"
FAR = "M78 16 44"
SESSION = {"base": "https://asterion-api.aleryos.com", "headers": {"authorization": "test"}}


def mine(address: str, distance: int) -> dict:
    return {"kind": "MINING", "address": address, "positionMilli": [distance, 0], "miningResourceType": "fer"}


def install(client, monkeypatch, rows: list) -> list:
    _scan(client)
    bot = _bot(client).target()
    monkeypatch.setattr(bot, "api_session", SESSION)
    monkeypatch.setattr(bot.miner, "_find_site", AsyncMock(side_effect=AssertionError("carte ouverte")))
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "test"
        assert request.url.host == "asterion-api.aleryos.com"
        if request.url.path == "/map/continuous/bootstrap":
            return httpx.Response(200, json={"success": True, "atlas": {"topologyId": "id", "manifestHash": "version"}})
        body = json.loads(request.content)
        assert body["contractVersion"] == 2 and body["topologyId"] == "id" and body["manifestHash"] == "version"
        if request.url.path == "/map/continuous/search":
            assert body["query"] == HOME
            return httpx.Response(200, json={"success": True, "results": [
                {"kind": "ADDRESS", "positionMilli": [0, 0], "address": HOME}]})
        assert request.url.path == "/galaxy/sectors/list"
        assert "MINING" not in body["hiddenKinds"] and "PLANET" in body["hiddenKinds"]
        calls.append(body)
        zone = body["scope"]
        items = [row for row in rows if scope_of(row["address"]) == (zone["sector"], zone["bandIndex"])]
        page = int(body.get("afterRef", 0))
        after = str(page + 1) if page + 1 < len(items) else None
        return httpx.Response(200, json={"success": True, "objects": items[page:page+1],
                                        "total": len(items), "nextAfterRef": after})

    transport = httpx.MockTransport(respond)
    original = httpx.AsyncClient
    monkeypatch.setattr(mining_sectors.httpx, "AsyncClient", lambda **kw: original(transport=transport, **kw))
    return calls


def test_manual_mine_excluded_even_from_another_planet(game_client, game, monkeypatch):
    calls = install(game_client, monkeypatch, [mine(NEAR, 1), mine(FAR, 2)])
    _set(game_client, slots=1)
    game.set_mine(active=[{"origin": "8-50-Concorde", "site": NEAR, "phase": "extraction"}])
    summary = _run(game_client)
    assert _sent(game) == [(FAR, 150000)], summary
    assert len(calls) == 2 and calls[1]["afterRef"] == "1"
    assert calls[0]["sessionId"] == calls[1]["sessionId"]


def test_multiple_departures_compare_pages_and_share_exclusions(game_client, game, monkeypatch):
    calls = install(game_client, monkeypatch, [mine(FAR, 2), mine(NEAR, 1)])
    _set(game_client)
    summary = _run(game_client)
    assert _sent(game) == [(NEAR, 150000), (FAR, 150000)], summary
    assert len(calls) == 2


def test_unavailable_at_last_check_cancels_launch(game_client, game, monkeypatch):
    install(game_client, monkeypatch, [mine(NEAR, 1)])
    _set(game_client, slots=1)
    cards = AsyncMock(side_effect=[[], [{"kind": "Forage", "origin": {"name": EGIDE}, "destination": {"address": NEAR}}]])
    monkeypatch.setattr(_bot(game_client).miner, "_cards", cards)
    assert "occupée" in _run(game_client) and not _sent(game)


def test_expand_and_remember_visited_bands(game_client, game, monkeypatch):
    calls = install(game_client, monkeypatch, [mine("M44 21 55", 1)])
    _set(game_client, slots=1)
    game.set_mine(mines=[["M44 21 55", "fer", 123, 123]])
    summary = _run(game_client)
    assert _sent(game) == [("M44 21 55", 150000)], summary
    assert len(calls) == 5 and _bot(game_client).minings.sector_cursor == 4


def test_resume_after_restart_and_reset_on_resource_change(tmp_path):
    store = MiningStore(str(tmp_path))
    settings = store.get()
    store.advance_sectors(settings, 4)
    other = MiningStore(str(tmp_path))
    assert other.sector_cursor == 4
    other.replace(dict(settings, planets=[EGIDE], resources=["cristal"], delay_min=0, delay_max=0))
    assert not other.sector_cursor


@pytest.mark.parametrize("case", ["loop", "missing", "foreign", "session", "wrong_game", "malformed"])
def test_failed_read_fails_closed(case):
    async def read():
        miner = SimpleNamespace(bot=SimpleNamespace(api_session=SESSION), _guard=AsyncMock(),
                                page=SimpleNamespace(url="https://aleryos.com/game/asterion/operations"))
        if case == "wrong_game":
            miner.page.url = "https://aleryos.com/game/kael/operations"
        data = {"success": True, "objects": [mine(NEAR, 1)], "total": 2}
        if case == "loop":
            data["nextAfterRef"] = "1"
        if case == "foreign":
            data.update(objects=[mine("R44 00 01", 1)], total=1)
        if case == "malformed":
            data["objects"][0]["positionMilli"] = [None, 1]
        handler = lambda r: httpx.Response(401 if case == "session" else 200, json=data)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await SectorReader(miner, client).mines(("M", 3))

    with pytest.raises(GameUiError):
        asyncio.run(read())

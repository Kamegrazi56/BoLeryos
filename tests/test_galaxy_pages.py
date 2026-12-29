"""Lecture commune de la galaxie, y compris les réponses reçues avant le défilement."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.explorer import ExplorationPass

EGIDE = "6-79-Egide"


@pytest.mark.parametrize("change", [{}, {"generation": 2}, {"windowId": "ailleurs"}, {"_after": "50"}])
def test_preloaded_mine_only_in_matching_window(change: dict, monkeypatch) -> None:
    monkeypatch.setattr("app.explorer.LIST_PAGE_WAIT_SECONDS", 0)
    reader = object.__new__(ExplorationPass)
    reader._scroll_list = AsyncMock()
    window = {"generation": 1, "windowId": "ici", "objects": [{"ref": str(i)} for i in range(25)],
              "pagination": {"total": 26, "nextAfterRef": "25"}}

    async def read() -> list:
        page = asyncio.get_running_loop().create_future()
        page.set_result({"generation": 1, "windowId": "ici", "_after": "25",
                         "objects": [{"ref": "24"}, {"ref": "25", "kind": "MINING"}], **change})
        return await reader._window_objects(window, [page], 1)

    rows = asyncio.run(read())
    assert len(rows) == reader.map_view["objects"] == (25 if change else 26)
    assert reader.map_view["truncated"] == bool(change)
    if not change:
        assert rows[-1]["kind"] == "MINING"
        reader._scroll_list.assert_not_awaited()


def test_missing_object_without_cursor_is_incomplete() -> None:
    reader = object.__new__(ExplorationPass)
    window = {"objects": [{"ref": "a"}, {"ref": "a"}], "pagination": {"total": 2}}
    assert asyncio.run(reader._window_objects(window, [], 1)) == [{"ref": "a"}]
    assert reader.map_view["truncated"]


def test_nearest_mine_can_be_on_a_later_page(game_client, game) -> None:
    assert len(game_client.post("/api/planets/scan").json()["planets"]) == 3
    game.set_exp(map_page_size=7)
    game.set_mine(mines=[["M78 16 44", "fer", 11650, 1650], ["M68 18 22", "fer", 11500, 1600]])
    miner = game_client.app.state.bot.miner
    site = game_client.portal.call(miner._find_site, EGIDE, {"resources": ["fer"]}, set(), [])
    assert site == {"address": "M68 18 22", "resource": "fer"}
    assert miner.map_view["pages"] > 1 and not miner.map_view["truncated"]


def test_compare_breaches_and_collect_all_errants(game_client, game) -> None:
    assert len(game_client.post("/api/planets/scan").json()["planets"]) == 3
    bot = game_client.app.state.bot
    game.set_exp(map_page_size=2)
    breach = game_client.portal.call(bot.explorer._find_breach, "8-50-Concorde")
    assert breach["address"] == "Z25 60 80" and breach["source"] == "carte"
    assert bot.explorer.map_view["pages"] > 1
    game.set_exp(map_page_size=4)
    targets = game_client.portal.call(bot.hacker._find_errants, EGIDE)
    assert [row["address"] for row in targets] == ["M69 37 24", "M69 34 68", "M69 41 02"]
    assert bot.hacker.map_view["pages"] > 1

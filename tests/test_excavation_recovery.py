"""Reprise des fouilles de Kael après un retour nocturne ou une carte incomplète."""

import time
from datetime import datetime
from unittest.mock import AsyncMock

from app.planning import TIMEZONE
from .test_excavation_event import DAY, _follow
from .test_excavator import EGIDE, _bot, _launched, _run, _scan, _set


def test_enabled_grid_allows_late_and_supplementary_lane_at_night(game_client, monkeypatch) -> None:
    store = _bot(game_client).excavations
    now = datetime(2026, 12, 24, 2, tzinfo=TIMEZONE).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    _follow(store, now - DAY, now + DAY)
    grid = {"enabled": True, "days": {"thu": [{"start": "00:15", "end": "00:00"}]}, "offset_min": 0, "offset_max": 0}
    store.set_event_settings({"event_schedule": grid})
    first = {"planet": EGIDE, "index": 0, "mira": False}
    extra = {**first, "index": 1}
    store.set_strategy({"event_id": "ev1", "specific_hours": True, "lanes": [
        {**first, "items": [{"start": now - 7200, "hours": 3}]}, {**extra, "items": [], "supplement": True}]})
    assert store.night_wait() == store.night_wait(first) == store.night_wait(extra) == 0
    now -= 115 * 60
    assert store.night_wait(first) > 0 and store.night_wait(extra) > 0


def test_unreadable_map_retries_return_before_other_missions(game_client, game, monkeypatch) -> None:
    _scan(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}])
    bot = _bot(game_client)
    store = bot.excavations
    now = time.time()
    _follow(store, now - DAY, now + DAY)
    store.set_daily({}, 6, "test", tried=[EGIDE])
    store.set_tracked([{"planet": EGIDE, "slot": 0, "site": "M58 80 21", "duration": 3, "end": now - 1, "ready": now}])
    monkeypatch.setattr(bot.excavator, "_read_event", AsyncMock(return_value=None))

    async def incomplete(*args) -> None:
        bot.excavator.map_view = {"views": 2, "objects": 25, "total": 94, "pages": 1, "free_announced": 34, "free_read": 0, "truncated": True}
        return None

    with monkeypatch.context() as patch:
        patch.setattr(bot.excavator, "_search_map", incomplete)
        from app.excavator import FREE_ROWS_JS
        evaluate = bot.excavator._eval

        async def read(script: str, *args):
            return [] if script == FREE_ROWS_JS else await evaluate(script, *args)

        patch.setattr(bot.excavator, "_eval", read)
        _run(game_client)
    assert not _launched(game)
    due = store.event_return_at(time.time())
    assert due and 0 < due - time.time() <= 60
    monkeypatch.setattr(time, "time", lambda: due + 1)
    _run(game_client)
    assert len(_launched(game)) == 1
    assert store.event_return_at(due + 1) > due + 3600


def test_grid_retry_precedes_late_return_and_resets_on_new_event(game_client, monkeypatch) -> None:
    bot = _bot(game_client)
    store = bot.excavations
    now = datetime(2026, 12, 24, 2, tzinfo=TIMEZONE).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    _follow(store, now - DAY, now + DAY)
    grid = {"enabled": True, "days": {"thu": [{"start": "00:15", "end": "00:00"}]}, "offset_min": 0, "offset_max": 0}
    store.set_event_settings({"event_schedule": grid})
    store.set_tracked([{"planet": EGIDE, "slot": 0, "duration": 3, "end": now + 7200, "ready": now + 7200}])
    store.retry_map({"planet": EGIDE, "index": 1})
    assert bot.excavator.next_due() == now + 60
    store.set_event({**store.event(), "id": "ev2"})
    assert bot.excavator.next_due() == now + 7200


def test_return_waits_for_planned_departure_without_losing_other_retries(game_client, monkeypatch) -> None:
    store = _bot(game_client).excavations
    now = datetime(2026, 12, 24, 2, tzinfo=TIMEZONE).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    _follow(store, now - DAY, now + DAY)
    store.returning_slots = {(EGIDE, 0), (EGIDE, 1)}
    store.defer_slot({"planet": EGIDE, "index": 0}, now + 900)
    assert store.event_return_at(now) == now + 900
    store.retry_map({"planet": EGIDE, "index": 1})
    assert store.event_return_at(now) == now + 60
    assert store.pending_slots == {(EGIDE, 0): now + 900, (EGIDE, 1): now + 60}


def test_excavations_read_96_objects_without_mixing_map_views(game_client, monkeypatch) -> None:
    """Kael : trois pages préchargées, dont les 18 places libres en fin de liste."""
    import asyncio

    excavator = _bot(game_client).excavator
    scroll = AsyncMock()
    monkeypatch.setattr(excavator, "_scroll_list", scroll)
    window = {"windowId": "colonie", "generation": 4, "pagination": {"total": 96, "nextAfterRef": "25"},
              "summary": {"freePlanets": 18}}
    objects = [{"kind": "PLANET"}] * 78 + [{"kind": "FREE_SLOT"}] * 18
    excavator.map_view = excavator._view_of(window, objects[:25], 1)

    async def read() -> list:
        pages = []
        for start in (75, 25, 50):
            page = {**window, "_after": str(start), "objects": objects[start:start + 25],
                    "nextAfterRef": str(start + 25) if start < 75 else None}
            for data in (page, dict(page, generation=3, objects=[]), dict(page, windowId="ker", objects=[])):
                future = asyncio.get_running_loop().create_future()
                future.set_result(data)
                pages.append(future)
        return await excavator._more_objects(window, pages)

    assert game_client.portal.call(read) == objects[25:]
    assert excavator.map_view == {"views": 1, "objects": 96, "total": 96, "pages": 4, "truncated": False,
                                  "free_announced": 18, "free_read": 18}
    scroll.assert_not_awaited()


def test_repeated_page_stops_without_counting_a_site_twice(game_client) -> None:
    import asyncio

    excavator = _bot(game_client).excavator
    window = {"windowId": "colonie", "generation": 4, "pagination": {"total": 96, "nextAfterRef": "25"}}
    excavator.map_view = excavator._view_of(window, [{}] * 25, 1)
    site = {"kind": "FREE_SLOT"}

    async def read() -> list:
        page = asyncio.get_running_loop().create_future()
        page.set_result({**window, "_after": "25", "objects": [site], "nextAfterRef": "25"})
        return await excavator._more_objects(window, [page])

    assert game_client.portal.call(read) == [site]
    assert excavator.map_view["truncated"] and excavator.map_view["free_read"] == 1

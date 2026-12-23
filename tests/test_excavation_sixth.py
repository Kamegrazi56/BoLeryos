"""Sixième place débloquée pendant une stratégie de cinq fouilles."""

import time

from app.excavation_strategy import missing_duration, sixth_lane
from .test_excavation_event import _mission, _runtime_entry, _search
from .test_excavator import CONCORDE, EGIDE, _bot, _launched, _run, _scan, _set


def test_sixth_requires_capacity_and_configured_team() -> None:
    keys = [{"planet": EGIDE, "index": i, "mira": False} for i in range(6)]
    saved = {"lanes": keys[:5]}
    assert sixth_lane(saved, keys, 5) is None
    assert sixth_lane(saved, keys[:5], 6) is None
    assert sixth_lane(saved, keys[::-1], 6)["index"] == 5
    assert sixth_lane({"lanes": keys}, keys, 6) is None


def test_sixth_deducts_running_and_planned_once_and_respects_margin() -> None:
    event = {"id": "ev1", "ends_at": 25 * 3600, "families": {
        "duration_3h": {"progress": 1, "goal": 3},
        "duration_6h": {"progress": 0, "goal": 6, "targets": [5, 6]},
        "duration_24h": {"progress": 0, "goal": 10, "targets": [1, 10]}}}
    tracked = [{"planet": EGIDE, "slot": 0, "duration": 3, "end": 3600, "event": "ev1"}]
    lane = {"planet": EGIDE, "index": 0, "mira": False, "items": [
        {"start": 0, "hours": 3, "launched": True}, {"start": 3600, "hours": 3}]}
    strategy = {"lanes": [lane]}
    assert missing_duration(event, strategy, tracked, 0, 3600) == 24
    assert missing_duration(event, strategy, tracked, 0, 3601) == 6
    assert missing_duration(event, strategy, tracked, 20 * 3600, 0) is None
    lane["items"].pop()
    assert missing_duration(event, strategy, tracked, 0, 0) == 3


def test_game_adds_only_one_sixth_lane_and_records_confirmed_launch(game_client, game, monkeypatch) -> None:
    _scan(game_client)
    game.set_runtime_events([_runtime_entry([_mission("duration_3h", 0, 5), _mission("duration_6h", 0, 1)])])
    _set(game_client, planets=[{"name": EGIDE, "copies": 4}, {"name": CONCORDE, "copies": 2}], mira="")
    _search(game_client)
    store = _bot(game_client).excavations
    monkeypatch.setattr(store, "night_wait", lambda slot=None: 0)
    now = time.time()
    lanes = [{"planet": EGIDE if i < 4 else CONCORDE, "index": i % 4, "mira": False, "follow_list": True,
              "items": [{"start": round(now + 3600), "hours": 3, "launched": False}]} for i in range(5)]
    store.set_strategy({"event_id": "ev1", "computed_at": now, "lanes": lanes, "delay_s": 0, "cut": None})
    result = _run(game_client)
    assert [a["hours"] for a in _launched(game)] == [6], result
    _run(game_client)
    saved = store.strategy()["lanes"]
    assert saved[:5] == lanes and len(saved) == 6
    assert saved[5]["planet"] == CONCORDE and saved[5]["index"] == 1
    assert len(saved[5]["items"]) == 1 and saved[5]["items"][0]["launched"]
    assert game_client.get("/api/excavations/event").json()["plan"]["lanes"][5][0]["hours"] == 6

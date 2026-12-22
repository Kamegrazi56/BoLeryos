"""Destination automatique, heure de Paris et rappel de secours."""
import time
from datetime import datetime

import pytest

from app import planning
from app.fleet_save_routes import Route, choose, local
from app.fleet_save_settings import SaveSettings

NOW = datetime(2026, 12, 21, 22, tzinfo=planning.TIMEZONE).timestamp()
HOURS = planning.validate({"enabled": True, "days": {"mon": [{"start": "20:00", "end": "23:00"}],
                                                   "tue": [{"start": "07:00", "end": "20:00"}]}})


def test_play_and_cargo() -> None:
    routes = [Route("B", 8 * 3600), Route("C", 9.75 * 3600), Route("D", 12 * 3600)]
    assert choose(routes, HOURS, NOW, NOW + 36000, None, 5, set()) == routes[1]
    assert choose(routes, HOURS, NOW, None, None, 5, set()) == routes[2]
    assert choose(routes, HOURS, NOW + 7200, None, None, 5, set()) is None


def test_return_or_no_departure() -> None:
    routes = [Route("B", 8 * 3600)]
    at = NOW + 11 * 3600
    assert choose(routes, HOURS, NOW, None, at, 5, set()) == Route("B", 28800, at)
    assert choose(routes, HOURS, NOW, None, at, 5, {"B"}) is None
    assert choose([Route("B", 1200)], HOURS, NOW, None, at, 5, set()) is None
    assert choose(routes, HOURS, NOW, None, NOW + 28800, 5, set()) is None
    assert choose([Route("B", 3570)], HOURS, NOW, None, NOW + 3570, 5, {"B"}) is None


@pytest.mark.parametrize("delay", [1500, 2400, 8000])
def test_one_ship(game_client, game, monkeypatch, delay: int) -> None:
    game.reset(flight_times={"M69 38 06": 800, "R59 75 43": 1500})
    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    monkeypatch.setattr(bot.scheduler, "_on", True)
    cfg = SaveSettings(combat=[">Lentus"], carriers=[], minutes=120, play={})
    bot.fleet_save.config.replace(cfg)
    at = int(time.time()) + delay
    body = {"origin": "8-50-Concorde", "settings": cfg.model_dump(), "single": True,
            "arrival": local(at).strftime("%Y-%m-%dT%H:%M:%S")}
    info = c.post("/api/fleet-save/departure", json=body).json()
    if delay == 8000:
        assert "aucun trajet" in info["message"] and not game.actions(), info
        return
    assert "en vol" in info["message"], info
    flight, = game.actions()
    assert flight["kind"] == "deployment"
    assert flight["target"] == "9-169-Strate" and int(flight["units"][">Lentus"]) == 1
    if delay == 1500:
        assert not bot.fleets.pending()
        return
    recall, = bot.fleets.pending()
    assert recall["fleet_save"] and recall["at"] == at
    assert not bot.scheduler.store.get("fleets")["enabled"]
    bot.planning.replace(planning.validate({"enabled": True, "days": {}}))
    assert bot.planning_pause() is None and bot.scheduler._due().id == "fleets"
    monkeypatch.setattr(bot.scheduler, "_on", False)
    assert not c.portal.call(bot.scheduler.step)
    monkeypatch.setattr(bot.scheduler, "_on", True)
    game.set_recall(mode="constant", return_seconds=100)
    bot.fleets.update(recall["id"], at=time.time() + 104)
    assert c.portal.call(bot.scheduler.step)
    assert [a["kind"] for a in game.actions()] == ["deployment", "recall"]
    assert bot.planning_pause()

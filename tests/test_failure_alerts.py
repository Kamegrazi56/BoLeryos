"""Alertes privées à la fin d'un passage automatique."""
import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from app.features import IncompletePass
from app.planets import GameUiError
from tests.test_discord import OWNER, _drive, _manager, _wait, fake_discord
from tests.test_explorer import CONCORDE, EGIDE, _launched, _scan, _set


@pytest.mark.parametrize("reason", ["sélecteur de planète introuvable", "refusée par le jeu"])
def test_failed_planet_and_successful_launch_share_one_private_alert(game_client, game, monkeypatch, reason):
    _scan(game_client)
    _set(game_client, planets=[CONCORDE, EGIDE])
    manager = game_client.app.state.manager
    bot = manager.resolve()
    bot.scheduler.store.update("explorations", {"min_minutes": 5, "max_minutes": 10})
    original = bot.explorer._find_breach

    async def find(planet):
        if planet == CONCORDE:
            raise GameUiError("sélecteur de planète introuvable")
        return await original(planet)

    if reason == "refusée par le jeu":
        original_target = bot.explorer._fill_target

        async def fill(address):
            return False if address == "Z25 60 80" else await original_target(address)

        monkeypatch.setattr(bot.explorer, "_fill_target", fill)
    else:
        monkeypatch.setattr(bot.explorer, "_find_breach", find)
    manager.message_sink = AsyncMock(return_value=True)
    game_client.portal.call(bot.scheduler._run, bot.scheduler._features["explorations"])
    game_client.portal.call(_wait, lambda: manager.message_sink.await_count > 0)
    manager.message_sink.assert_awaited_once()
    message = manager.message_sink.await_args.args[0]
    assert "Explorations" in message and CONCORDE in message and reason in message
    assert [a["planet"] for a in _launched(game)] == [EGIDE]


def test_discord_private_message_and_refusal(settings, tmp_path, fake_discord):
    async def steps(manager, discord):
        manager.message_sink = discord.notify_owners
        bot = manager.resolve()
        scheduler = bot.scheduler
        scheduler.store.update("constructions", {"min_minutes": 5, "max_minutes": 10})
        feature = replace(scheduler._features["constructions"], run=AsyncMock(side_effect=IncompletePass("arrêt du transport")))
        await scheduler._run(feature)
        await _wait(lambda: fake_discord.dms)
        [dm] = fake_discord.dms
        assert dm["to"] == OWNER and "Asterion" in dm["content"] and "arrêt du transport" in dm["content"]
        fake_discord.dm_refused = True
        await scheduler._run(feature)
        await _wait(lambda: any("non envoyée" in e["msg"] for e in bot.logs()))
        assert len(fake_discord.dms) == 1

    _drive(settings, tmp_path, fake_discord, steps)


@pytest.mark.parametrize("case", ["quota", "recovery", "attention", "exception", "disabled"])
def test_only_final_failures_are_reported(settings, tmp_path, case):
    manager = _manager(settings, tmp_path)
    manager.message_sink = AsyncMock(return_value=None if case == "disabled" else True)
    bot = manager.resolve()
    scheduler = bot.scheduler
    scheduler.store.update("constructions", {"min_minutes": 5, "max_minutes": 10})
    scheduler._recovery_wait = 0
    scheduler._on = True
    bot.recovery_screen = AsyncMock(side_effect=[case == "recovery", False])
    bot.retry_recovery = AsyncMock()

    async def action(session):
        if case in ("exception", "disabled"):
            raise ValueError("détail confidentiel")
        if case == "attention" or (case == "recovery" and not bot.retry_recovery.await_count):
            for _ in range(2):
                session.log("lancement non confirmé", "warn", kind="attention")
        return "quota quotidien atteint"

    async def run():
        await scheduler._run(replace(scheduler._features["constructions"], run=action))
        await asyncio.gather(*bot._tasks)

    asyncio.run(run())
    if case in ("quota", "recovery"):
        manager.message_sink.assert_not_awaited()
        return
    manager.message_sink.assert_awaited_once()
    text = manager.message_sink.await_args.args[0]
    assert "détail confidentiel" not in text
    assert text.count("lancement non confirmé") == 1 if case == "attention" else "ValueError" in text
    assert not any("non envoyée" in entry["msg"] for entry in bot.logs())


def test_grouped_failures_exclude_normal_waits(settings, tmp_path):
    manager = _manager(settings, tmp_path)
    manager.message_sink = AsyncMock(return_value=True)
    bot = manager.resolve()
    scheduler = bot.scheduler

    async def action(session):
        session.excavator._skip("Colonie 1", "repos nocturne")
        session.explorer._skip("Colonie 2", "places actives")
        for index in range(4):
            session.excavator._skip(f"Site {index}", "cible refusée", failed=True)
        return "aucun départ"

    async def run():
        await scheduler._run(replace(scheduler._features["excavations"], run=action))
        await asyncio.gather(*bot._tasks)

    asyncio.run(run())
    manager.message_sink.assert_awaited_once()
    text = manager.message_sink.await_args.args[0]
    assert "repos nocturne" not in text and "places actives" not in text
    assert text.count("cible refusée") == 3 and "1 autre" in text

"""Alertes dans le salon Discord à la fin d'un passage automatique."""
import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from app.features import IncompletePass
from app.planets import GameUiError
from tests.test_discord import CHANNEL, OWNER, _drive, _manager, _wait, fake_discord
from tests.test_explorer import CONCORDE, EGIDE, _launched, _scan, _set


@pytest.mark.parametrize("reason", ["sélecteur de planète introuvable", "refusée par le jeu"])
def test_failed_planet_and_successful_launch_share_one_alert(game_client, game, monkeypatch, reason):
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


def test_discord_channel_message_and_refusal(settings, tmp_path, fake_discord):
    async def steps(manager, discord):
        manager.message_sink = discord.notify_channel
        await _wait(lambda: fake_discord.channel_messages.get(CHANNEL))
        bot = manager.resolve()
        scheduler = bot.scheduler
        scheduler.store.update("constructions", {"min_minutes": 5, "max_minutes": 10})
        feature = replace(scheduler._features["constructions"], run=AsyncMock(side_effect=IncompletePass("arrêt du transport")))
        await scheduler._run(feature)
        await _wait(lambda: any("message accepté dans le salon" in e["msg"] for e in bot.logs()))
        [alert] = fake_discord.alerts(CHANNEL)
        assert "Asterion" in alert["content"] and "arrêt du transport" in alert["content"]
        fake_discord.refused_channels.add(CHANNEL)
        await scheduler._run(feature)
        await _wait(lambda: any("non envoyée" in e["msg"] for e in bot.logs()))
        assert len(fake_discord.alerts(CHANNEL)) == 1

    _drive(settings, tmp_path, fake_discord, steps, panel_channel=CHANNEL)
    assert set(fake_discord.channel_messages) == {CHANNEL} and not fake_discord.dm_requests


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


@pytest.mark.parametrize("refused", [False, True])
def test_channel_alert_route_uses_live_client_without_playing(client, fake_discord, monkeypatch, refused):
    from app.discord_gateway import DiscordClient
    from tests.test_discord import TOKEN

    clients = []
    init = DiscordClient.__init__

    def local_client(self, store, runner):
        init(self, store, runner, api=f"http://127.0.0.1:{fake_discord.port}")
        clients.append(self)

    monkeypatch.setattr(DiscordClient, "__init__", local_client)
    fake_discord.team_members = [OWNER, "777777777777777777"]
    manager = client.app.state.manager
    default_bot = manager.resolve()
    monkeypatch.setattr(manager, "_kick", lambda bot: None)
    manager.create("Kael")
    route = "/api/instances/kael/discord/test"
    assert client.post(route).status_code == 409
    assert client.put("/api/discord", json={"enabled": True, "token": TOKEN}).is_success
    client.portal.call(_wait, lambda: clients and clients[0].state == "connected")
    assert "salon" in client.post(route).json()["detail"]
    assert client.put("/api/discord", json={"panel_channel": CHANNEL}).is_success
    client.portal.call(_wait, lambda: fake_discord.channel_messages.get(CHANNEL))
    assert client.post(route).status_code == 409
    assert client.post("/api/instances/inconnue/discord/test").status_code == 404
    assert client.post("/api/instances/compte/discord/test").status_code == 409
    client.portal.call(manager.start, "kael")
    bot = manager.resolve("kael")
    assert client.post(route, headers={"Origin": "http://other.example"}).status_code == 403
    if refused:
        fake_discord.refused_channels.add(CHANNEL)
    response = client.post(route, json={"message": "texte externe"})
    assert client.post(route).status_code == 429
    assert client.post(f"/api/instances/{manager.default_id}/discord/test").status_code == 429
    assert not any("Discord :" in e["msg"] for e in default_bot.logs())
    assert not bot.scheduler.on and bot._page is None
    assert set(fake_discord.channel_messages) == {CHANNEL} and not fake_discord.dm_requests
    if refused:
        assert response.status_code == 502 and not fake_discord.alerts(CHANNEL)
        assert any("non envoyée" in e["msg"] for e in bot.logs())
    else:
        assert response.json() == {"accepted": True}
        [alert] = fake_discord.alerts(CHANNEL)
        assert alert["content"].startswith("**Kael**")
        assert "TEST" in alert["content"] and "texte externe" not in alert["content"]
        assert any("message accepté dans le salon" in e["msg"] for e in bot.logs())

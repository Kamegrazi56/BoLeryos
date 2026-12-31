"""Alerte d'attaque : repérage des attaques entrantes dans les Capteurs (faux jeu), un seul message par attaque, jamais
d'action dans le jeu. Le texte d'une vraie carte d'attaque n'a pas pu être relevé : le faux jeu la reproduit à partir de la
structure connue des cartes (type de mission en première ligne)."""

import time
from functools import partial

from app.attacks import AlertMemory, alert_text, incoming_attacks
from app.discord_gateway import DiscordClient
from tests.test_discord import CHANNEL, TOKEN, _wait, fake_discord  # noqa: F401 (fixture)

MINE = {"M69 38 06", "Z25 95 16"}


def _fleet(kind="Attaque", origin="Q10 20 30", target="M69 38 06", arrival=None, units="1200 U"):
    arrival = time.time() + 900 if arrival is None else arrival
    return {"key": f"{kind}|{origin}|{target}", "kind": kind, "units": units, "arrival_at": arrival,
            "origin": {"name": "Base ennemie", "coords": origin}, "destination": {"name": "Colonie", "coords": target}}


def test_only_attacks_aimed_at_my_planets_count():
    fleets = [_fleet(), _fleet("Transport"), _fleet("Sonde"), _fleet(target="K1 1 1"), _fleet(origin="Z25 95 16")]
    assert incoming_attacks(fleets, MINE) == [fleets[0]]  # ni transport, ni espionnage, ni attaque ailleurs, ni sortante


def test_without_my_planet_list_every_attack_is_kept():
    fleets = [_fleet(target="K1 1 1"), _fleet("Transport")]
    assert incoming_attacks(fleets, set()) == [fleets[0]]


def test_memory_signals_each_attack_once_even_when_the_arrival_estimate_drifts():
    memory, attack = AlertMemory(), _fleet()
    assert memory.is_new(attack)
    memory.remember(attack)
    assert not memory.is_new({**attack, "arrival_at": attack["arrival_at"] + 5})
    assert memory.is_new({**attack, "arrival_at": attack["arrival_at"] + 1800})  # une seconde vague arrive plus tard
    memory.forget_over(now=attack["arrival_at"] + 4000)
    assert memory.is_new(attack)  # l'attaque est finie depuis longtemps : oubliée


def test_message_gives_origin_target_force_and_arrival():
    text = alert_text(_fleet(arrival=1000.0 + 600), now=1000.0)
    assert "Base ennemie (Q10 20 30)" in text and "Colonie (M69 38 06)" in text
    assert "1200 U" in text and "environ 10 min" in text


def _attack(**kw):
    now = time.time()
    return {"type": "Attaque", "arrival": "06:56:16", "countdown": "", "units": "1200 U", "start": now - 100, "end": now + 600,
            "origin": {"planet": "Base ennemie", "coords": "Q10 20 30", "player": "Pirate"},
            "destination": {"planet": "6-79-Egide", "coords": "M69 38 06", "player": "KameGrazi"}, **kw}


def _run(client):
    return client.portal.call(client.app.state.bot.attack_alert.run_pass)


def _wire(client):
    sent: list[str] = []

    async def sink(text: str):
        sent.append(text)
        return True

    bot = client.app.state.bot
    bot.on_alert = sink
    if not bot.supervisor.scanned_planets:
        client.post("/api/planets/scan")
    return sent


def test_an_incoming_attack_sends_one_message_then_stays_quiet(game_client, game):
    sent = _wire(game_client)
    game.set_movements([_attack()])
    assert "1 attaque(s) entrante(s), 1 signalée(s)" in _run(game_client)
    assert len(sent) == 1 and "Q10 20 30" in sent[0] and "M69 38 06" in sent[0]
    assert "déjà signalée" in _run(game_client) and len(sent) == 1
    assert game.actions() == []  # lecture seule


def test_no_attack_no_message(game_client, game):
    sent = _wire(game_client)
    game.set_movements([{**_attack(), "type": "Sonde"}])
    assert _run(game_client) == "aucune attaque entrante" and sent == []


def test_a_refused_message_is_retried_at_the_next_pass(game_client, game):
    _wire(game_client)
    bot = game_client.app.state.bot
    answers = iter([False, True])
    sent: list[str] = []

    async def flaky(text: str):
        sent.append(text)
        return next(answers)

    bot.on_alert = flaky
    game.set_movements([_attack()])
    assert "0 signalée(s)" in _run(game_client)
    assert "1 signalée(s)" in _run(game_client)
    assert len(sent) == 2


def test_attack_retries_only_in_the_current_panel_channel(game_client, game, fake_discord, monkeypatch):
    local = partial(DiscordClient, api=f"http://127.0.0.1:{fake_discord.port}")
    monkeypatch.setattr("app.discord_gateway.DiscordClient", local)
    settings = {"enabled": True, "token": TOKEN, "panel_channel": CHANNEL}
    assert game_client.put("/api/discord", json=settings).is_success
    game_client.portal.call(_wait, lambda: fake_discord.channel_messages.get(CHANNEL))
    game_client.post("/api/planets/scan").raise_for_status()
    game.set_movements([_attack()])

    fake_discord.refused_channels.add(CHANNEL)
    assert "0 signalée(s)" in _run(game_client)
    assert any("vérifiez la connexion, le salon" in entry["msg"] for entry in game_client.app.state.bot.logs())
    new_channel = "555555555555555555"
    assert game_client.put("/api/discord", json={"panel_channel": new_channel}).is_success
    game_client.portal.call(_wait, lambda: fake_discord.channel_messages.get(new_channel))
    assert "1 signalée(s)" in _run(game_client)
    assert "déjà signalée" in _run(game_client)
    [alert] = fake_discord.alerts(new_channel)
    assert "Q10 20 30" in alert["content"] and "M69 38 06" in alert["content"]
    assert set(fake_discord.channel_messages) == {CHANNEL, new_channel}
    assert not fake_discord.alerts(CHANNEL) and not fake_discord.dm_requests
    assert game.actions() == []

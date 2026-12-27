"""Motifs des refus sur les données du calcul et dans le journal du faux jeu."""

from collections import Counter

import pytest

from app.diagnostics import disabled_reason, launch_reason, technical_error
from app.explorer import LAUNCH_STATE_JS
from app.fleet_funding import Offer, plan
from app.funding_diagnostics import refusal
from tests.test_transport import _bot, _run, _transports, _two_donors


@pytest.mark.parametrize(("stock", "held", "room", "slots", "why"), [
    (100, 25, 100, 16, "Fer disponible 75/100, manque 25, réserve locale 25"),
    (100, 0, 40, 16, "soute totale 40/100"),
    (100, 0, 100, 0, "aucune place de mission libre"),
])
def test_actual_limits(stock: int, held: int, room: int, slots: int, why: str) -> None:
    offers = {"A": Offer(Counter(Fer=stock), Counter(Fer=held), room)}
    free = {}
    need = {"Fer": 100}
    assert not plan(offers, need, 0, slots, available=free)
    assert why in refusal(offers, free, need, slots)


def test_combined_capacity() -> None:
    offers = {"A": Offer(Counter(Fer=50, Cristal=50), Counter(), 60),
              "B": Offer(Counter(Éther=100, Fer=1), Counter(), 100)}
    free = {}
    need = {"Fer": 50, "Cristal": 50}
    assert not plan(offers, need, 0, 16, available=free)
    assert "répartition incompatible" in refusal(offers, free, need, 16)


def test_real_slot_refusal_on_copy(game_client, game) -> None:
    _two_donors(game_client, game)
    game.set_exc(missions_max=3)
    _run(game_client)
    assert not _transports(game)
    msg = next(e["msg"] for e in _bot(game_client).events(100) if "rien n'a pu" in e["msg"])
    entry = next(e for e in game_client.get("/api/status").json()["logs"] if e["msg"] == msg)
    data = entry["transport"]
    assert data["state"] == "blocked" and data["slots"] == 1 and data["maximum"] == 3
    assert len(data["donors"]) == 2 and data["need"]["Fer"] > 0
    assert "places de mission insuffisantes" in msg and "Besoin" in msg and "soute" in msg, msg


def test_unreadable_button_and_costs(game_client) -> None:
    page = _bot(game_client)._page
    game_client.portal.call(page.set_content, "<main><button disabled>Lancer</button><div>Énergie insuffisante</div></main>")
    assert "Énergie insuffisante" in game_client.portal.call(launch_reason, page, LAUNCH_STATE_JS)
    game_client.portal.call(page.set_content, "<main></main>")
    assert "aucun motif lisible" in game_client.portal.call(launch_reason, page, LAUNCH_STATE_JS)
    assert "stock illisible" in disabled_reason({"Fer": 1}, {}, "grisé")


def test_no_secret_in_error() -> None:
    text = technical_error(TimeoutError("secret"), "lecture des stocks")
    assert "délai" in text and "secret" not in text


def test_known_quest_limits() -> None:
    from app.quests import idle_reason

    board = {"accepted": None, "occupied": 1, "rerolls": 1}
    assert "compteur illisible — acceptations" in idle_reason(board, set(), "", None, {})
    board["accepted"] = 5
    assert "limite atteinte" in idle_reason(board, set(), "", None, {})


def test_partial_donor_funding() -> None:
    offers = {"A": Offer(Counter(Fer=900), Counter(Fer=1000), 1000, flexible=True),
              "B": Offer(Counter(Fer=1100), Counter(Fer=1000), 1000)}
    free = {}
    need = {"Fer": 500}
    assert not plan(offers, need, 0, 2, available=free)
    assert "Fer disponible 100/500" in refusal(offers, free, need, 2)


def test_unconfirmed_debit(game_client, monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app import transporter

    worker = _bot(game_client).transporter
    times = iter((0, 0.1, 0.2, 9))
    monkeypatch.setattr(transporter, "time", SimpleNamespace(monotonic=lambda: next(times)))
    monkeypatch.setattr(worker, "_stocks", AsyncMock(return_value={"Fer": 1367000}))
    game_client.portal.call(worker._confirm_send, {"Fer": 1367000}, {}, 0, {"Fer": 442}, "Colonie 6 vers Colonie 9")
    msg = _bot(game_client).events(1)[0]["msg"]
    assert "dernière lecture 1367000" in msg and "envoi attendu 442" in msg and "Départ incertain" in msg


def test_excluded_donors_in_journal(game_client, game) -> None:
    from tests.test_transport import EGIDE, STRATE

    _two_donors(game_client, game)
    game.set_stocks(1, Fer=0, Cristal=0)
    game.set_stocks(2, Fer=0, Cristal=0)
    _run(game_client)
    assert not _transports(game)
    msg = next(e["msg"] for e in _bot(game_client).events(100) if "aucune donneuse" in e["msg"])
    for donor in (EGIDE, STRATE):
        assert f"{donor} — aucun surplus utile" in msg


def test_repeated_wait_is_logged_once() -> None:
    import asyncio
    from tests.test_features import enable, make, manual

    scheduler, bot, _, runs = make(blocker=lambda: "contrôle manuel")
    enable(scheduler, "a")

    async def check() -> None:
        manual(scheduler)
        for _ in range(3):
            assert not await scheduler.step()

    asyncio.run(check())
    assert not runs
    assert [feature for text, feature in bot.tags if "contrôle manuel" in text] == ["a"]

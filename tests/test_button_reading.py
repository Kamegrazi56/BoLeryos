"""Fiches du faux jeu avec commandes absentes, grisées ou ambiguës."""

from unittest.mock import AsyncMock, Mock

import pytest

from app.researcher import MARK_BUTTON_JS, READ_LAB_JS
from app.shipyard import MARK_SHIP_JS, READ_SHIPS_JS


def test_ship_without_controls_stays_visible_but_cannot_launch(game_client, monkeypatch) -> None:
    bot = game_client.app.state.bot
    call = game_client.portal.call
    page = bot._page
    call(page.set_content, """<article><div><span>Anode</span><span>En service : 47</span>
        <span>Militaire</span></div><button>File pleine</button></article>""")
    [model] = call(page.evaluate, READ_SHIPS_JS)["cards"]
    assert (model["name"], model["owned"], model["kind"]) == ("Anode", "47", "Militaire")
    assert not model["can"] and not call(page.evaluate, MARK_SHIP_JS, ["anode", "data-target"])
    blocked, done = AsyncMock(), Mock()
    monkeypatch.setattr(bot.shipper, "_blocked_card", blocked)
    monkeypatch.setattr(bot.ships, "mark_done", done)
    line = dict(mode="target", amount=47, item="Anode")
    call(bot.shipper._line, "Colonie", line)
    done.assert_called_once_with(line, "Colonie")
    blocked.assert_not_awaited()
    call(bot.shipper._line, "Colonie", dict(line, amount=48))
    blocked.assert_awaited_once()
    done.assert_called_once()


@pytest.mark.parametrize("feature", ["producer", "device_producer", "recruiter"])
def test_target_before_disabled_max(game_client, monkeypatch, feature: str) -> None:
    bot = game_client.app.state.bot
    task = getattr(bot, feature)
    call = game_client.portal.call
    line = dict(mode="target", amount=10, item="Pilote", population="pilote")
    html = """<main><section><span>10</span><h3>Pilote</h3><span>F: 20</span>
        <input type="number"><button disabled>MAX</button><button>Recruter</button>
        <button>Lancer</button></section></main>"""
    if feature == "producer":
        html = """<section><span title="Pilote">Pilote</span><span>×10</span><span>F: 20</span>
            <input placeholder="Qté"><button disabled>MAX</button><button title="Produire"></button></section>"""
    done, log = Mock(), Mock()
    monkeypatch.setattr(bot.populations if feature == "recruiter" else task.store, "mark_done", done)
    monkeypatch.setattr(task.bot, "log", log)
    call(bot._page.set_content, html)
    call(task._line, "Colonie", line)
    done.assert_called_once_with(line, "Colonie")
    log.assert_not_called()
    call(bot._page.set_content, html.replace("10", "?"))
    call(task._line, "Colonie", line)
    done.assert_called_once()
    assert "illisible" in log.call_args.args[0]


def test_lab_only_marks_a_unique_enabled_research_button(game_client) -> None:
    page = game_client.app.state.bot._page
    call = game_client.portal.call
    for extra, allowed in [
        ("<button>Rechercher</button>", True),
        ("<button aria-label='Rechercher'></button>", True),
        ("<button aria-disabled='true'>Rechercher</button>", False),
        ("<button>Rechercher</button><button>Rechercher</button>", False),
        ("<button>File pleine</button>", False),
    ]:
        call(page.set_content, f"<main><div><h3>Optique</h3><button>Détails</button>{extra}</div></main>")
        [card] = call(page.evaluate, READ_LAB_JS)
        assert card["disabled"] is not allowed
        assert call(page.evaluate, MARK_BUTTON_JS, ["optique", "data-target"]) is allowed
        assert not call(page.evaluate, "() => document.querySelector('button').hasAttribute('data-target')")

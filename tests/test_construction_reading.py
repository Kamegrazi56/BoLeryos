"""Lecture des donneuses sans dépendre du bouton de lancement."""

from unittest.mock import AsyncMock

import pytest

from app.builder import Card, GameUiError, READ_CARDS_JS

PLANET = "Colonie 5"
LINES = {PLANET: [{"building": "mine-de-fer", "level": 28}]}


def test_full_queue_preserves_level_and_costs(game_client) -> None:
    page = game_client.app.state.bot._page
    html = """<section><div><span>Niv. 27</span><span>+1</span><h3>Mine de Fer</h3></div>
        <div><span>Fer</span><span>Ressources insuffisantes</span><span>4,646 M</span>
        <span>Cristal</span><span>1,162 M</span><span>Durée</span><span>2j 3h</span>
        <button disabled>File pleine</button></div></section>"""
    game_client.portal.call(page.set_content, html)
    [raw] = game_client.portal.call(page.evaluate, READ_CARDS_JS)
    card = Card(raw)
    assert card.busy and not card.has_upgrade and card.disabled
    assert card.level == 27 and card.costs == {"Fer": 4646000, "Cristal": 1162000}
    game_client.portal.call(page.evaluate, """() => {
        document.querySelector('button').remove();
        document.querySelector('section > div:last-child').lastElementChild.remove();
        document.querySelector('section > div:last-child').lastElementChild.remove();
    }""")
    [without_button] = game_client.portal.call(page.evaluate, READ_CARDS_JS)
    assert Card(without_button).costs == card.costs
    assert not Card(without_button).has_upgrade


def test_donor_reserves_without_upgrade_and_rejects_unknown_cost(game_client, monkeypatch) -> None:
    donor = game_client.app.state.bot.transporter
    donor.begin(LINES)
    card = Card(dict(name="Mine de Fer", level=27, costs={"Fer": "200"}, disabled=True, hasUpgrade=False, duration=""))
    cards = {"mine de fer": ("Industrie", card)}
    monkeypatch.setattr(donor, "_construction_cards", AsyncMock(return_value=(None, cards)))
    monkeypatch.setattr(donor, "_stocks", AsyncMock(return_value={"Fer": 500, "Cristal": 300, "Éther": 100}))
    read = game_client.portal.call
    assert read(donor._local_offer, PLANET).available(True)["Fer"] == 300
    card.costs = {"Fer": None}
    assert read(donor._local_offer, PLANET) is None
    assert "coût" in donor._excluded[PLANET]
    card.busy = True
    offer = read(donor._local_offer, PLANET)
    assert not offer.reserve and offer.available(False)["Fer"] == 500
    donor._stocks.return_value["Fer"] = None
    assert read(donor._local_offer, PLANET) is None
    assert "stock illisible" in donor._excluded[PLANET]
    donor._stocks.return_value["Fer"] = 500
    cards.clear()
    donor.begin(LINES, [{"name": PLANET, "levels": {"mine-de-fer": 28}}])
    assert read(donor._local_offer, PLANET).available(True)["Fer"] == 500
    donor.begin(LINES)
    assert read(donor._local_offer, PLANET) is None


def test_wrong_planet_after_tab_change_stops_reading(game_client, monkeypatch) -> None:
    donor = game_client.app.state.bot.transporter
    for method in ("_open_page", "_select_planet", "_settle"):
        monkeypatch.setattr(donor, method, AsyncMock())
    monkeypatch.setattr(donor, "_current_planet", AsyncMock(side_effect=[PLANET, "Colonie 6"]))
    reader = AsyncMock(return_value={})
    monkeypatch.setattr(donor, "_read_cards", reader)
    lines = LINES[PLANET] + [{"building": "caserne", "level": 15}]
    with pytest.raises(GameUiError, match="planète inattendue"):
        game_client.portal.call(donor._construction_cards, PLANET, lines)
    reader.assert_awaited_once()

"""Dons de jetons d'alliance : seulement à la technologie prioritaire, tous / 1 / 2 par passage, jamais d'étoile cliquée."""

import pytest

from app.alliance import AllianceError, AllianceSettings, validate


def _bot(client):
    return client.app.state.bot


def _run(client):
    return client.portal.call(_bot(client).token_giver.run_pass)


def _tokens(game):
    return [(a["tech"], a["count"]) for a in game.actions() if a["kind"] == "token"]


def _forbidden(game):
    return [a for a in game.actions() if a["kind"] == "forbidden"]


@pytest.mark.parametrize("amount", ["all", 1, 2])
def test_valid_amounts(amount):
    assert validate({"amount": amount}) == {"amount": amount}


@pytest.mark.parametrize("amount", [0, 3, "tous", True, None])
def test_invalid_amounts_are_refused(amount):
    with pytest.raises(AllianceError, match="tous, 1 ou 2"):
        validate({"amount": amount})


def test_the_setting_is_saved(tmp_path):
    AllianceSettings(str(tmp_path)).replace({"amount": 2})
    assert AllianceSettings(str(tmp_path)).get() == {"amount": 2}


def test_the_api_saves_the_amount(client):
    assert client.get("/api/alliance").json()["settings"] == {"amount": "all"}
    assert client.put("/api/alliance", json={"amount": 1}).json()["settings"] == {"amount": 1}
    assert client.put("/api/alliance", json={"amount": 5}).status_code == 422


def test_all_tokens_go_to_the_priority_technology(game_client, game):
    summary = _run(game_client)
    assert summary == "5 jeton(s) donné(s) à Forge du Bastion", summary
    assert _tokens(game) == [("Forge du Bastion", 5)] and _forbidden(game) == []


def test_two_tokens_then_nothing_when_none_is_left(game_client, game):
    game_client.put("/api/alliance", json={"amount": 2})
    assert _run(game_client) == "2 jeton(s) donné(s) à Forge du Bastion"
    assert _tokens(game) == [("Forge du Bastion", 1), ("Forge du Bastion", 1)]
    game.set_alliance(tokens=0)
    assert _run(game_client) == "aucun jeton d'alliance disponible"


def test_one_token_when_two_are_asked_but_one_is_left(game_client, game):
    game_client.put("/api/alliance", json={"amount": 2})
    game.set_alliance(tokens=1)
    assert _run(game_client) == "1 jeton(s) donné(s) à Forge du Bastion"


def test_stock_depleted_before_the_donation_is_reported_as_empty(game_client, game, monkeypatch):
    giver = game_client.app.state.bot.token_giver
    find_priority = giver._find_priority

    async def find_after_depletion(kind: str) -> dict | None:
        game.set_alliance(tokens=0)
        await giver._open_techs()
        return await find_priority(kind)

    monkeypatch.setattr(giver, "_find_priority", find_after_depletion)
    assert _run(game_client) == "aucun jeton d'alliance disponible"
    assert _tokens(game) == []


def test_nothing_without_a_priority_technology(game_client, game, monkeypatch):
    monkeypatch.setattr("app.alliance.PRIORITY_WAIT_SECONDS", 0.5)  # le test n'attend pas les 6 s réelles
    game.set_alliance(priority="")
    assert "aucune technologie n'est la priorité" in _run(game_client)
    assert _tokens(game) == [] and _forbidden(game) == []


def test_a_click_without_effect_is_reported(game_client, game):
    game_client.put("/api/alliance", json={"amount": 1})
    game.set_alliance(no_effect=True)
    assert "non confirmé" in _run(game_client)


def test_a_member_without_rights_still_gives_to_the_priority(game_client, game):
    """Vrai jeu (Kael, 26/11) : sans droits de chef, pas d'étoile-bouton ; la priorité n'est qu'une icône « X est la priorité… »."""
    game.set_alliance(leader=False)
    assert _run(game_client) == "5 jeton(s) donné(s) à Forge du Bastion"
    assert _tokens(game) == [("Forge du Bastion", 5)] and _forbidden(game) == []


def test_a_member_without_rights_and_without_priority_gives_nothing(game_client, game, monkeypatch):
    monkeypatch.setattr("app.alliance.PRIORITY_WAIT_SECONDS", 0.5)
    game.set_alliance(leader=False, priority="")
    assert "aucune technologie n'est la priorité" in _run(game_client)
    assert _tokens(game) == []

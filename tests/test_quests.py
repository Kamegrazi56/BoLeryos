"""Quêtes quotidiennes : règle de décision (pure) puis passage complet sur le faux jeu."""

import pytest

from app.quest_catalog import doable, kind_of
from app.quests import decide


def _card(title, status="Disponible", buttons=("Accepter", "Actualiser")):
    return {"title": title, "status": status, "buttons": [{"label": b, "disabled": False} for b in buttons]}


def _board(cards, accepted=0, rerolls=0, occupied=0):
    return {"accepted": accepted, "rerolls": rerolls, "occupied": occupied, "cards": cards}


FOUILLES = "Terminer des fouilles : 5"
ATTAQUES = "Mener des attaques PvP : 3"


def test_catalog_recognises_titles_by_their_beginning():
    assert kind_of("Terminer des fouilles pour cumuler : 4 h").features == ("excavations",)
    assert kind_of(FOUILLES).features == ("excavations",)
    assert kind_of("Terminer des explorations des Piliers : 3").exploration_method == "PILLARS"
    assert kind_of("Faire don de technologies d'alliance : 10").features == ("alliance_tokens",)  # apostrophe droite ou courbe
    assert kind_of(ATTAQUES).features == ()  # type connu, mais jamais rempli par le bot
    assert kind_of("Piller en PvE : 1 000 000").features == ()
    assert kind_of("Une quête ajoutée par le jeu depuis : 3") is None  # inconnue : traitée comme hors du bot


def test_a_quest_needs_an_enabled_feature_and_the_right_exploration_method():
    assert doable(FOUILLES, {"excavations"}, "PILLARS")
    assert not doable(FOUILLES, {"minings"}, "PILLARS")
    assert doable("Terminer des explorations de flotte : 2", {"explorations"}, "FLEET")
    assert not doable("Terminer des explorations de flotte : 2", {"explorations"}, "PILLARS")
    assert doable("Terminer des explorations de tout type : 2", {"explorations"}, "PILLARS")
    assert doable("Produire des vaisseaux / des composants : 3", {"components"}, "PILLARS")


def test_claim_comes_first_then_accept_then_reroll():
    done = _card("Terminer des bâtiments : 1", "Réussie", ("Récupérer",))
    board = _board([_card(ATTAQUES), done, _card(FOUILLES)], occupied=1)
    first = decide(board, {"excavations"}, "")
    assert (first.verb, first.index) == ("Récupérer", 1)
    board = _board([_card(ATTAQUES), _card(FOUILLES)])
    action = decide(board, {"excavations"}, "")
    assert (action.verb, action.index) == ("Accepter", 1)
    action = decide(_board([_card(ATTAQUES)]), {"excavations"}, "")
    assert (action.verb, action.index) == ("Actualiser", 0)


@pytest.mark.parametrize("counters", [
    {"accepted": 5, "occupied": 0}, {"accepted": 2, "occupied": 2},
])
def test_no_accept_or_reroll_when_the_game_limits_are_reached(counters):
    board = _board([_card(FOUILLES), _card(ATTAQUES)], **counters)
    assert decide(board, {"excavations"}, "") is None


def test_no_reroll_after_three_and_never_a_disabled_button():
    assert decide(_board([_card(ATTAQUES)], rerolls=3), {"excavations"}, "") is None
    locked = _card(FOUILLES)
    locked["buttons"][0]["disabled"] = True
    assert decide(_board([locked]), {"excavations"}, "") is None
    assert decide(_board([_card(FOUILLES)], accepted=None), {"excavations"}, "") is None  # compteur illisible : rien


# --- Passage complet sur le faux jeu -----------------------------------------------------------------------------------

def _dq(game):
    return [(a["verb"], a["title"]) for a in game.actions() if a["kind"] == "dquest"]


def _enable(bot, *ids):
    for fid in ids:
        bot.scheduler.store.update(fid, {"enabled": True, "min_minutes": 30, "max_minutes": 60})


def test_a_pass_claims_accepts_and_rerolls_what_the_bot_can_do(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "excavations")
    game.set_daily(
        [{"title": "Terminer des bâtiments : 2", "status": "Réussie", "progress": 2, "goal": 2},
         {"title": ATTAQUES, "status": "Disponible", "progress": 0, "goal": 3},
         {"title": FOUILLES, "status": "Disponible", "progress": 0, "goal": 5}],
        pool=["Terminer des fouilles pour cumuler : 4 h"])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("quêtes : 1 récupérée(s), 2 acceptée(s), 1 actualisée(s)"), result
    assert _dq(game) == [("claim", "Terminer des bâtiments : 2"), ("accept", FOUILLES), ("reroll", "Terminer des fouilles pour cumuler : 4 h"),
                         ("accept", "Terminer des fouilles pour cumuler : 4 h")]


def test_nothing_is_accepted_when_no_matching_feature_is_enabled(game_client, game):
    bot = game_client.app.state.bot
    game.set_daily([{"title": FOUILLES, "status": "Disponible", "progress": 0, "goal": 5}], pool=[])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("rien à faire"), result
    assert _dq(game) == []


def test_the_old_quests_tab_without_a_daily_board_is_left_alone(game_client, game):
    bot = game_client.app.state.bot
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result == "aucune quête quotidienne affichée"
    assert _dq(game) == []


# --- Liste complète des types de quêtes (onglet Réglages › Quêtes) -------------------------------------------------------

def test_the_catalog_lists_every_quest_type_of_the_game_once():
    from app.quest_catalog import QUEST_TYPES

    assert len(QUEST_TYPES) == 36
    assert len({t.key for t in QUEST_TYPES}) == len({t.title for t in QUEST_TYPES}) == 36
    assert all(kind_of(t.title + " : 3") is t for t in QUEST_TYPES)  # chaque intitulé se reconnaît sur une carte


def test_api_quests_returns_all_types_with_the_bot_feature_that_fills_them(game_client):
    data = game_client.get("/api/quests").json()["types"]
    assert len(data) == 36
    fouilles = next(t for t in data if t["key"] == "finish_excavations")
    assert fouilles["features"] == [{"id": "excavations", "label": "Fouilles"}]
    pillars = next(t for t in data if t["key"] == "finish_explorations_pillars")
    assert pillars["method"] == "PILLARS"
    assert next(t for t in data if t["key"] == "perform_pvp_attacks")["features"] == []  # jamais remplie par le bot

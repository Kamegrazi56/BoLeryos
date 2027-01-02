"""Quêtes quotidiennes : règle de décision (pure) puis passage complet sur le faux jeu."""

import asyncio
import time

import pytest

from app.quest_catalog import DECLARED_OBJECTIVES, LEVELS, QUEST_TYPES, declared_view, doable, kind_of, objective_of
from app.quest_settings import defaults
from app.quests import decide


def _card(title, status="Disponible", buttons=("Accepter", "Actualiser")):
    return {"title": title, "status": status, "buttons": [{"label": b, "disabled": False} for b in buttons]}


def _board(cards, accepted=0, rerolls=0, occupied=0):
    return {"accepted": accepted, "rerolls": rerolls, "occupied": occupied, "cards": cards}


def _decide(board, enabled, method="", accept=None, reroll=None):
    """`decide` avec les cases par défaut des réglages, sauf indication contraire."""
    base = defaults()
    return decide(board, enabled, method, set(base["accept"] if accept is None else accept), set(base["reroll"] if reroll is None else reroll))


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


def test_the_legacy_switch_cannot_enable_automatic_shipyard_quests() -> None:
    for title in ("Produire des vaisseaux / des composants : 3", "Augmenter vos points de vaisseaux / de composants de 2 %"):
        assert not doable(title, {"ships"}, "PILLARS")
        key = kind_of(title).key
        assert _decide(_board([_card(title)]), set()) is None
        assert _decide(_board([_card(title)]), {"ships"}, accept=[key], reroll=[]) is None
        assert _decide(_board([_card(title)]), set(), accept=[key], reroll=[key]).verb == "Actualiser"


def test_claim_comes_first_then_accept_then_reroll():
    done = _card("Terminer des bâtiments : 1", "Réussie", ("Récupérer",))
    board = _board([_card(ATTAQUES), done, _card(FOUILLES)], occupied=1)
    first = _decide(board, {"excavations"}, "")
    assert (first.verb, first.index) == ("Récupérer", 1)
    board = _board([_card(ATTAQUES), _card(FOUILLES)])
    action = _decide(board, {"excavations"}, "")
    assert (action.verb, action.index) == ("Accepter", 1)
    action = _decide(_board([_card(ATTAQUES)]), {"excavations"}, "")
    assert (action.verb, action.index) == ("Actualiser", 0)


@pytest.mark.parametrize("counters", [
    {"accepted": 5, "occupied": 0}, {"accepted": 2, "occupied": 2},
])
def test_no_accept_or_reroll_when_the_game_limits_are_reached(counters):
    board = _board([_card(FOUILLES), _card(ATTAQUES)], **counters)
    assert _decide(board, {"excavations"}, "") is None


def test_no_reroll_after_three_and_never_a_disabled_button():
    assert _decide(_board([_card(ATTAQUES)], rerolls=3), {"excavations"}, "") is None
    locked = _card(FOUILLES)
    locked["buttons"][0]["disabled"] = True
    assert _decide(_board([locked]), {"excavations"}, "") is None
    assert _decide(_board([_card(FOUILLES)], accepted=None), {"excavations"}, "") is None  # compteur illisible : rien


# --- Passage complet sur le faux jeu -----------------------------------------------------------------------------------

def _dq(game):
    return [(a["verb"], a["title"]) for a in game.actions() if a["kind"] == "dquest"]


EXC_BASE = {"duration": 3, "units": {"Scientifique": 100}, "copies": 1, "fouilles": [], "planets": [{"name": "6-79-Egide", "copies": 6}],
            "per_slot": False, "mira": "", "delay_min": 0, "delay_max": 0, "max_rt": None}


def _excavations(bot, **patch):
    """Fouilles réglées pour les tests de faisabilité : par défaut 6 Fouilles simultanées de 3 h, sans délai de relance."""
    bot.excavations.replace({**EXC_BASE, **patch})


def _enable(bot, *ids):
    for fid in ids:
        bot.scheduler.store.update(fid, {"enabled": True, "min_minutes": 30, "max_minutes": 60})


def test_a_pass_claims_accepts_and_rerolls_what_the_bot_can_do(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "excavations")
    _excavations(bot)
    game.set_daily(
        [{"title": "Terminer des bâtiments : 2", "status": "Réussie", "progress": 2, "goal": 2},
         {"title": ATTAQUES, "status": "Disponible", "progress": 0, "goal": 3},
         {"title": FOUILLES, "status": "Disponible", "progress": 0, "goal": 5}],
        pool=["Terminer des fouilles pour cumuler : 4 h"])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("quêtes : 1 récupérée(s), 2 acceptée(s), 1 actualisée(s)"), result
    assert _dq(game) == [("claim", "Terminer des bâtiments : 2"), ("accept", FOUILLES), ("reroll", "Terminer des fouilles pour cumuler : 4 h"),
                         ("accept", "Terminer des fouilles pour cumuler : 4 h")]


def test_reward_claim_waits_longer_for_confirmation(game_client, game, monkeypatch):
    from app import quests

    bot = game_client.app.state.bot
    title = "Terminer des bâtiments : 2"
    game.set_daily([{"title": title, "status": "Réussie", "progress": 2, "goal": 2}])
    monkeypatch.setattr(quests, "ACTION_WAIT_SECONDS", 0.3)

    async def delay_confirmation(route):
        response = await route.fetch()
        await asyncio.sleep(0.75)
        await route.fulfill(response=response)

    async def run():
        await bot.quest_pass.page.route("**/api/dquest", delay_confirmation)
        return await bot.quest_pass.run_pass()

    assert game_client.portal.call(run).startswith("quêtes : 1 récupérée(s)")
    assert _dq(game) == [("claim", title)]


def test_nothing_is_accepted_when_no_matching_feature_is_enabled(game_client, game):
    bot = game_client.app.state.bot
    game.set_daily([{"title": FOUILLES, "status": "Disponible", "progress": 0, "goal": 5}], pool=[])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("rien à faire"), result
    assert _dq(game) == []


def test_saved_ship_quests_remain_manual_when_the_bot_runs(game_client, game) -> None:
    bot = game_client.app.state.bot
    bot.quest_settings.replace({"accept": ["produce_ships_components", "gain_ship_component_points"], "reroll": []})
    game.set_daily([{"title": title, "status": "Disponible", "progress": 0, "goal": 3} for title in (
        "Produire des vaisseaux / des composants : 3", "Augmenter vos points de vaisseaux / de composants de 2 %")])
    assert not bot.quest_settings.accepts()
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")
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


# --- Cases « Accepter » / « Actualiser » par type ---------------------------------------------------------------------------

def test_defaults_reproduce_the_old_behaviour_accept_what_the_bot_fills_reroll_the_rest():
    base = defaults()
    from app.quest_catalog import NEVER_ACCEPTED

    assert set(base["accept"]) == {t.key for t in QUEST_TYPES if t.features} - NEVER_ACCEPTED
    assert set(base["reroll"]) == {t.key for t in QUEST_TYPES if not t.features} - NEVER_ACCEPTED
    assert not set(base["accept"]) & set(base["reroll"])


def test_an_unticked_type_is_neither_accepted_nor_rerolled():
    board = _board([_card(FOUILLES), _card(ATTAQUES)])
    assert _decide(board, {"excavations"}, accept=[], reroll=[]) is None


def test_a_ticked_type_the_bot_cannot_fill_is_accepted_for_the_player_to_do():
    board = _board([_card(ATTAQUES)])
    action = _decide(board, set(), accept=["perform_pvp_attacks"])
    assert (action.verb, action.title) == ("Accepter", ATTAQUES)


def test_a_ticked_type_the_bot_fills_needs_its_feature_enabled_otherwise_it_is_rerolled_if_allowed():
    board = _board([_card(FOUILLES)])
    assert _decide(board, set(), accept=["finish_excavations"], reroll=[]) is None  # fonctionnalité Fouilles désactivée
    action = _decide(board, set(), accept=["finish_excavations"], reroll=["finish_excavations"])
    assert action.verb == "Actualiser"


def test_a_type_can_be_ticked_for_reroll_even_when_the_bot_fills_it():
    board = _board([_card(FOUILLES)])
    action = _decide(board, {"excavations"}, accept=[], reroll=["finish_excavations"])
    assert action.verb == "Actualiser"


def test_api_quests_returns_every_type_and_the_ticked_boxes(game_client):
    body = game_client.get("/api/quests").json()
    assert len(body["types"]) == 36 and body["customized"] is False
    from app.quest_catalog import NEVER_ACCEPTED

    assert set(body["settings"]["accept"]) == {t.key for t in QUEST_TYPES if t.features} - NEVER_ACCEPTED
    fouilles = next(t for t in body["types"] if t["key"] == "finish_excavations")
    assert fouilles["features"] == [{"id": "excavations", "label": "Fouilles"}]
    assert next(t for t in body["types"] if t["key"] == "finish_explorations_pillars")["method"] == "PILLARS"
    assert next(t for t in body["types"] if t["key"] == "perform_pvp_attacks")["features"] == []


def test_api_saves_the_boxes_and_refuses_unknown_types(game_client):
    ok = game_client.put("/api/quests", json={"accept": ["finish_excavations"], "reroll": ["spend_echos"]}, headers={"Origin": "http://testserver"})
    assert ok.status_code == 200 and ok.json()["customized"] is True
    saved = game_client.get("/api/quests").json()["settings"]
    assert (saved["accept"], saved["reroll"]) == (["finish_excavations"], ["spend_echos"]) and saved["margin_percent"] == 25  # marge non envoyée : gardée
    assert game_client.app.state.bot.quest_settings.accepts() == {"finish_excavations"}
    bad = game_client.put("/api/quests", json={"accept": ["inconnu"], "reroll": []}, headers={"Origin": "http://testserver"})
    assert bad.status_code == 422
    assert game_client.get("/api/quests").json()["settings"]["accept"] == ["finish_excavations"]  # refus : rien n'a changé


def test_the_saved_boxes_survive_a_restart(tmp_path):
    from app.quest_settings import QuestSettings

    first = QuestSettings(str(tmp_path))
    first.replace({"accept": ["spend_echos", "finish_buildings"], "reroll": []})
    again = QuestSettings(str(tmp_path))
    assert again.customized and again.accepts() == {"spend_echos", "finish_buildings"} and again.rerolls() == set()


def test_a_pass_follows_the_boxes_of_the_player(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "excavations")
    _excavations(bot)
    bot.quest_settings.replace({"accept": ["finish_excavations", "finish_excavation_hours"], "reroll": ["perform_pvp_attacks"]})
    game.set_daily(
        [{"title": "Terminer des bâtiments : 2", "status": "Disponible", "progress": 0, "goal": 2},
         {"title": ATTAQUES, "status": "Disponible", "progress": 0, "goal": 3},
         {"title": FOUILLES, "status": "Disponible", "progress": 0, "goal": 5}],
        pool=["Terminer des fouilles pour cumuler : 4 h"])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("quêtes : 2 acceptée(s), 1 actualisée(s)"), result
    assert _dq(game) == [("accept", FOUILLES), ("reroll", "Terminer des fouilles pour cumuler : 4 h"),
                         ("accept", "Terminer des fouilles pour cumuler : 4 h")]  # « Terminer des bâtiments » : aucune case, laissée telle quelle


# --- Relevé des niveaux vus sur les cartes -------------------------------------------------------------------------------

def test_levels_match_the_base_rewards_given_by_the_game_wiki():
    assert LEVELS == (("Vert", 200, 1, 2), ("Bleu", 400, 2, 4), ("Violet", 700, 3, 8))


def test_the_objective_is_what_follows_the_type_title():
    assert objective_of("Dépenser des Échos : 100") == "100"
    assert objective_of("Terminer des fouilles pour cumuler : 96 h") == "96 h"
    assert objective_of("Faire don de technologies d'alliance : 7") == "7"
    assert objective_of("Recycler en PvP pour 0,5 % de vos points en valeur de Fer") == "pour 0,5 % de vos points en valeur de Fer"
    assert objective_of("Une quête inconnue : 3") == ""


def test_seen_cards_are_noted_by_type_and_xp_and_kept_across_a_restart(tmp_path):
    from app.quest_seen import QuestSeen

    seen = QuestSeen(str(tmp_path))
    cards = [{"title": "Dépenser des Échos : 100", "xp": 700, "echos": 3, "duration": "8 h"},
             {"title": "Dépenser des Échos : 20", "xp": 200, "echos": 1, "duration": "2 h"},
             {"title": "Dépenser des Échos : 100", "xp": 700, "echos": 3, "duration": "8 h"},  # déjà vue : pas une nouveauté
             {"title": "Une quête inconnue : 3", "xp": 400, "echos": 2, "duration": "4 h"},  # type inconnu : ignorée
             {"title": "Mener des attaques PvP : 3", "xp": None, "echos": None, "duration": ""}]  # gain illisible : ignorée
    assert seen.record(cards) == 2
    again = QuestSeen(str(tmp_path)).get()
    assert set(again) == {"spend_echos"}
    assert again["spend_echos"]["700"]["objectives"] == ["100"] and again["spend_echos"]["200"]["objectives"] == ["20"]
    assert again["spend_echos"]["700"]["duration"] == "8 h" and again["spend_echos"]["700"]["echos"] == 3


def test_a_pass_notes_every_card_it_reads(game_client, game):
    bot = game_client.app.state.bot
    game.set_daily(
        [{"title": "Dépenser des Échos : 100", "status": "Disponible", "progress": 0, "goal": 100, "xp": 700, "echos": 3, "hours": 8},
         {"title": "Terminer des fouilles : 2", "status": "Disponible", "progress": 0, "goal": 2, "xp": 200, "echos": 1, "hours": 2}], pool=[])
    bot.quest_settings.replace({"accept": [], "reroll": []})
    game_client.portal.call(bot.quest_pass.run_pass)
    seen = bot.quest_seen.get()
    assert seen["spend_echos"]["700"]["objectives"] == ["100"] and seen["finish_excavations"]["200"]["objectives"] == ["2"]
    assert seen["finish_excavations"]["200"]["duration"] == "2 h" and seen["finish_excavations"]["200"]["echos"] == 1


def test_the_scan_button_reads_the_cards_without_clicking_any_action(game_client, game):
    game.set_daily([{"title": "Dépenser des Échos : 50", "status": "Disponible", "progress": 0, "goal": 50, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    res = game_client.post("/api/quests/scan", headers={"Origin": "http://testserver"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["result"] == "1 carte(s) lue(s), 1 nouveauté(s) notée(s)"
    assert body["seen"]["spend_echos"]["400"]["objectives"] == ["50"] and body["levels"][2]["xp"] == 700
    assert _dq(game) == []  # lecture seule : ni accepter, ni actualiser, ni récupérer


# --- Relevé manuel hors planning ------------------------------------------------------------------------------------------

def _close_by_planning(client):
    """Bot sur ON sans aucune plage : la supervision ferme la page du jeu (comme à la fin d'une plage)."""
    bot = client.app.state.bot
    bot.planning.replace({"enabled": True, "days": {}, "offset_min": 0, "offset_max": 0})
    bot.scheduler._on = True  # ON sans lancer la boucle : le test pilote lui-même la supervision
    assert client.portal.call(bot.supervisor.ensure_ready) == "hors planning — aucune plage prévue"
    assert bot._page.url == "about:blank"
    return bot


async def _scan_while_supervising(bot):
    """Ce que fait la boucle du bot : la supervision tourne pendant le relevé, puis une dernière fois quand il est fini."""
    import asyncio

    task = asyncio.create_task(bot.quest_pass.scan_now())
    while not task.done():
        await bot.supervisor.ensure_ready()
        await asyncio.sleep(0.2)
    result = await task
    await bot.supervisor.ensure_ready()
    return result


def test_a_manual_scan_outside_the_planning_reopens_the_game_reads_the_cards_then_closes_it(game_client, game):
    game.set_daily([{"title": "Dépenser des Échos : 50", "status": "Disponible", "progress": 0, "goal": 50, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    bot = _close_by_planning(game_client)
    try:
        result = game_client.portal.call(_scan_while_supervising, bot)
        assert result == "1 carte(s) lue(s), 1 nouveauté(s) notée(s)", result
        assert bot.quest_seen.get()["spend_echos"]["400"]["objectives"] == ["50"]
        assert _dq(game) == []  # lecture seule
        assert bot._page.url == "about:blank"  # le planning reprend la main : le jeu est refermé
        assert bot.quest_pass.scanning is False
        assert bot.planning_pause() == "hors planning — aucune plage prévue"
    finally:
        bot.scheduler._on = False


def test_a_manual_scan_is_refused_under_manual_control_and_while_another_one_runs(game_client):
    bot = _close_by_planning(game_client)
    try:
        bot._manual = True
        res = game_client.post("/api/quests/scan", headers={"Origin": "http://testserver"})
        assert res.status_code == 409 and "manuel" in res.json()["detail"]
        bot._manual = False
        bot.quest_pass.scanning = True
        res = game_client.post("/api/quests/scan", headers={"Origin": "http://testserver"})
        assert res.status_code == 409 and "déjà en cours" in res.json()["detail"]
    finally:
        bot._manual = False
        bot.quest_pass.scanning = False
        bot.scheduler._on = False


# --- Objectifs indiqués par le joueur -----------------------------------------------------------------------------------------

def test_declared_objectives_are_the_ones_given_by_the_player():
    assert DECLARED_OBJECTIVES["spend_echos"] == {"Bleu": "50"}
    assert DECLARED_OBJECTIVES["alliance_technology_donations"] == {"Violet": "9"}
    assert DECLARED_OBJECTIVES["finish_excavation_hours"] == {"Bleu": "48 h"} and DECLARED_OBJECTIVES["finish_excavations"] == {"Violet": "12"}  # 46 h corrigé en 48 h
    assert DECLARED_OBJECTIVES["finish_mining_operations"] == {"Bleu": "4"}
    for key in ("produce_defenses", "produce_population_units", "produce_ships_components", "produce_special_devices"):
        assert DECLARED_OBJECTIVES[key] == {"Vert": "500", "Bleu": "2 000", "Violet": "5 000"}  # les quatre types de production : mêmes objectifs (15/12)
    for key in ("gain_building_points", "gain_technology_points", "gain_population_points", "gain_ship_component_points", "gain_defense_points", "gain_device_points"):
        assert DECLARED_OBJECTIVES[key] == {"Vert": "2 %", "Bleu": "4 %", "Violet": "6 %"}
    assert set(DECLARED_OBJECTIVES) <= {t.key for t in QUEST_TYPES}  # que des types existants
    assert "spend_astrium" not in DECLARED_OBJECTIVES  # « pour les autres je ne sais pas » : rien d'inventé
    assert "finish_exploration_hours" not in DECLARED_OBJECTIVES and "finish_explorations_all" not in DECLARED_OBJECTIVES  # pas dans la liste du 15/12


def test_declared_status_is_to_verify_confirmed_or_different_by_comparing_numbers():
    seen = {"produce_defenses": {"700": {"objectives": ["5\u202f000"]}, "400": {"objectives": ["1 500"]}},
            "gain_building_points": {"400": {"objectives": ["de 4 %"]}},
            "spend_echos": {}}
    view = declared_view(seen)
    assert view["produce_defenses"]["Violet"] == {"objective": "5 000", "status": "confirmé"}  # espace fine ou normale : même nombre
    assert view["produce_defenses"]["Bleu"]["status"] == "différent"  # carte bleue vue à 1 500, annoncée 2 000
    assert view["produce_defenses"]["Vert"]["status"] == "à vérifier"  # aucune carte verte vue
    assert view["gain_building_points"]["Bleu"]["status"] == "confirmé" and view["gain_building_points"]["Vert"]["status"] == "à vérifier"
    assert view["spend_echos"]["Bleu"]["status"] == "à vérifier"


def test_declared_objectives_never_change_what_the_bot_does():
    # « Dépenser des Échos » a un objectif indiqué, « Dépenser de l'Astrium » aucun : le bot les traite pareil (type non rempli : actualisé par défaut)
    with_declared = _decide(_board([_card("Dépenser des Échos : 50")]), set())
    without = _decide(_board([_card("Dépenser de l’Astrium : 50")]), set())
    assert (with_declared.verb, without.verb) == ("Actualiser", "Actualiser")
    assert _decide(_board([_card("Dépenser des Échos : 50")]), set(), accept=[], reroll=[]) is None  # cases décochées : rien, objectif connu ou non


def test_api_quests_returns_the_declared_objectives_with_their_status(game_client):
    body = game_client.get("/api/quests").json()
    assert body["declared"]["spend_echos"]["Bleu"] == {"objective": "50", "status": "à vérifier"}
    assert body["declared"]["finish_excavations"]["Violet"]["objective"] == "12"


def test_a_computed_value_shown_after_acceptance_is_not_noted_as_a_percent_objective(tmp_path):
    from app.quest_seen import QuestSeen

    seen = QuestSeen(str(tmp_path))
    seen.record([{"title": "Augmenter vos points de bâtiments de 4 %", "xp": 400, "echos": 2, "duration": "4 h"}])
    seen.record([{"title": "Augmenter vos points de bâtiments : 8 922", "xp": 400, "echos": 2, "duration": "4 h"}])  # carte acceptée : valeur calculée
    seen.record([{"title": "Terminer des fouilles : 6", "xp": 400, "echos": 2, "duration": "4 h"}])  # type en nombre : gardé
    got = seen.get()
    assert got["gain_building_points"]["400"]["objectives"] == ["de 4 %"] and got["finish_excavations"]["400"]["objectives"] == ["6"]


def test_an_old_survey_with_a_computed_value_is_cleaned_when_loaded(tmp_path):
    import json

    from app.quest_seen import QuestSeen

    (tmp_path / "quest_seen.json").write_text(json.dumps({"gain_building_points": {"400": {"echos": 2, "duration": "4 h", "objectives": ["de 4 %", "8 922"]}}}), encoding="utf8")
    assert QuestSeen(str(tmp_path)).get()["gain_building_points"]["400"]["objectives"] == ["de 4 %"]


def test_surveys_of_several_instances_are_merged_for_display():
    from app.quest_seen import merge_seen

    kael = {"spend_echos": {"700": {"echos": 3, "duration": "8 h", "objectives": ["100"], "last_seen": "2026-12-11"}}}
    asterion = {"spend_echos": {"700": {"echos": 3, "duration": "8 h", "objectives": ["100", "120"], "last_seen": "2026-12-12"},
                                "200": {"echos": 1, "duration": "2 h", "objectives": ["20"], "last_seen": "2026-12-12"}},
                "finish_mining_operations": {"400": {"echos": 2, "duration": "4 h", "objectives": ["4"], "last_seen": "2026-12-12"}}}
    merged = merge_seen([kael, asterion])
    assert merged["spend_echos"]["700"]["objectives"] == ["100", "120"] and merged["spend_echos"]["700"]["last_seen"] == "2026-12-12"
    assert merged["spend_echos"]["200"]["objectives"] == ["20"] and merged["finish_mining_operations"]["400"]["objectives"] == ["4"]
    assert kael["spend_echos"]["700"]["objectives"] == ["100"]  # les relevés d'origine ne sont pas modifiés


def test_api_quests_shows_what_every_instance_has_seen(game_client):
    bot = game_client.app.state.bot
    bot.quest_seen.record([{"title": "Dépenser des Échos : 20", "xp": 200, "echos": 1, "duration": "2 h"}])
    body = game_client.get("/api/quests").json()
    assert body["seen"]["spend_echos"]["200"]["objectives"] == ["20"]


def test_surveys_of_stopped_instances_are_read_from_their_folder(tmp_path):
    import json

    from app.quest_seen import all_surveys, merge_seen

    for name, objective in (("kael", "100"), ("asterion", "50")):
        folder = tmp_path / "instances" / name
        folder.mkdir(parents=True)
        (folder / "quest_seen.json").write_text(json.dumps({"spend_echos": {"400": {"echos": 2, "duration": "4 h", "objectives": [objective], "last_seen": "2026-12-12"}}}), encoding="utf8")
    (tmp_path / "instances" / "sans-releve").mkdir()  # une instance qui n'a encore rien relevé : ignorée
    merged = merge_seen(all_surveys(str(tmp_path), {}))
    assert sorted(merged["spend_echos"]["400"]["objectives"]) == ["100", "50"]
    assert all_surveys(None, {"x": {}}) == [{"x": {}}]  # sans dossier de données : seulement l'instance en cours


# --- Nature de l'objectif ---------------------------------------------------------------------------------------------------

def test_every_type_has_a_nature_taken_from_the_game_code():
    from app.quest_catalog import nature_of

    assert nature_of("spend_echos") == "des Échos à dépenser" and nature_of("spend_astrium") == "de l'Astrium à dépenser"
    assert nature_of("finish_excavation_hours") == "des heures cumulées" and nature_of("finish_exploration_hours") == "des heures cumulées"
    assert nature_of("gain_building_points") == "un pourcentage de vos points (dans la catégorie)"
    assert nature_of("loot_pvp_value") == "un pourcentage de votre valeur totale (en équivalent Fer)"
    assert nature_of("finish_mining_operations") == "un nombre (d'actions ou d'éléments)"
    natures = {nature_of(t.key) for t in QUEST_TYPES}
    assert len(natures) == 6  # nombre, heures, Échos, Astrium, % de points, % de valeur
    assert sum(1 for t in QUEST_TYPES if nature_of(t.key).startswith("un pourcentage")) == 15  # 6 « points » + 9 « valeur en Fer »


def test_api_quests_gives_the_nature_of_each_type(game_client):
    types = {t["key"]: t for t in game_client.get("/api/quests").json()["types"]}
    assert types["spend_echos"]["nature"] == "des Échos à dépenser" and all(t["nature"] for t in types.values())


# --- Relevé automatique quotidien ------------------------------------------------------------------------------------------------

def test_the_daily_auto_survey_reads_the_cards_once_a_day_even_with_the_feature_off(game_client, game):
    game.set_daily([{"title": "Dépenser des Échos : 50", "status": "Disponible", "progress": 0, "goal": 50, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    bot = game_client.app.state.bot
    assert bot.scheduler.store.get("quests")["enabled"] is False and bot.quest_scan_day.due()
    result = game_client.portal.call(bot.quest_pass.auto_tick)
    assert result == "1 carte(s) lue(s), 1 nouveauté(s) notée(s)", result
    assert bot.quest_seen.get()["spend_echos"]["400"]["objectives"] == ["50"] and not bot.quest_scan_day.due()
    assert _dq(game) == []  # lecture seule
    assert game_client.portal.call(bot.quest_pass.auto_tick) is None  # une seule fois par jour
    assert any("relevé automatique du jour" in e["msg"] for e in bot.logs(20))


def test_a_pass_of_the_feature_counts_as_the_daily_survey(game_client, game):
    game.set_daily([{"title": "Dépenser des Échos : 50", "status": "Disponible", "progress": 0, "goal": 50, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    bot = game_client.app.state.bot
    bot.quest_settings.replace({"accept": [], "reroll": []})
    game_client.portal.call(bot.quest_pass.run_pass)
    assert not bot.quest_scan_day.due()
    assert game_client.portal.call(bot.quest_pass.auto_tick) is None


def test_the_daily_auto_survey_never_reopens_the_game_at_night_nor_under_manual_control(game_client, game):
    game.set_daily([{"title": "Dépenser des Échos : 50", "status": "Disponible", "progress": 0, "goal": 50, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    bot = _close_by_planning(game_client)  # hors planning : page du jeu fermée
    try:
        assert game_client.portal.call(bot.quest_pass.auto_tick) is None and bot.quest_scan_day.due()
        assert bot._page.url == "about:blank"  # rien n'a rouvert le jeu
    finally:
        bot.scheduler._on = False
    bot._manual = True
    try:
        assert game_client.portal.call(bot.quest_pass.auto_tick) is None and bot.quest_scan_day.due()
    finally:
        bot._manual = False


def test_the_scan_day_is_kept_across_a_restart(tmp_path):
    from app.quest_seen import QuestScanDay

    first = QuestScanDay(str(tmp_path))
    assert first.due()
    first.mark_today()
    assert not QuestScanDay(str(tmp_path)).due()


# --- Étape 1 : dons d'alliance acceptés seulement s'ils sont faisables à temps ----------------------------------------------------

DONS7 = "Faire don de technologies d’alliance : 7"


def _gifts(game):
    return [(a["tech"], a["count"]) for a in game.actions() if a["kind"] == "token"]


def _alliance_setup(bot, game, tokens, title=DONS7, hours=4, xp=400):
    game.set_alliance(tokens=tokens)
    game.set_daily([{"title": title, "status": "Disponible", "progress": 0, "goal": 7, "xp": xp, "echos": 2, "hours": hours}], pool=[])
    bot.quest_settings.replace({"accept": ["alliance_technology_donations"], "reroll": []})


def test_the_simulation_follows_the_stock_the_return_of_tokens_the_margin_and_the_planning():
    from app.quest_plans import simulate, verdict

    online = lambda m: True  # noqa: E731
    assert simulate(7, 240, 6, 100, online, 25)[0] is True  # 6 d'un coup + 1 au bout de 100 min : fini avant 180 min
    assert simulate(9, 480, 6, 120, online, 25) == (True, 360)  # 6 + 3 jetons (à 120, 240, 360 min) : pile dans les 75 % de 8 h
    assert simulate(9, 480, 6, 120, online, 40)[0] is False  # marge de 40 % : 288 min seulement, il manque un jeton
    assert simulate(7, 240, 6, 100, lambda m: m < 50, 25)[0] is False  # bot hors plage quand le 7e jeton revient : il reste 1 jeton non donné
    assert verdict(9, 480, 6, 120, online, 25)["verdict"] == "accept"
    assert verdict(7, 240, 2, 100, online, 25)["verdict"] == "wait"  # 2 en stock : faisable en laissant les jetons s'accumuler
    assert verdict(9, 120, 6, 100, online, 25)["verdict"] == "no"  # 9 jetons en 2 h : impossible, même avec 6 en stock
    wait = verdict(9, 480, 0, 120, online, 25)
    assert wait["verdict"] == "wait" and wait["accept_in"] > 0


def test_a_donation_quest_is_accepted_when_feasible_and_the_stock_is_given_at_once(game_client, game):
    bot = game_client.app.state.bot
    _alliance_setup(bot, game, tokens=6)
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("quêtes : 1 acceptée(s)"), result
    assert _dq(game) == [("accept", DONS7)]
    assert _gifts(game) == [("Forge du Bastion", 6)]  # tout le stock, dès l'acceptation
    plans = bot.quest_plans.get()
    assert len(plans) == 1 and plans[0]["title"] == DONS7 and plans[0]["target"] == 7 and plans[0]["next_token_at"] > plans[0]["accepted_at"]
    assert bot.token_giver.hold_until == 0.0
    assert bot.quest_pass.next_due() is not None and not bot.quest_pass.needs_loop()  # repasse au prochain jeton


def test_a_donation_quest_waits_and_pauses_the_token_donations_when_the_stock_is_too_low(game_client, game):
    bot = game_client.app.state.bot
    _alliance_setup(bot, game, tokens=2)
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("rien à faire"), result
    assert _dq(game) == [] and _gifts(game) == []  # pas acceptée, aucun don
    assert bot.token_giver.hold_until > 0  # les dons de jetons sont en pause : les jetons s'accumulent
    assert game_client.portal.call(bot.token_giver.run_pass).startswith("en pause")
    assert _gifts(game) == []
    assert bot.quest_pass.next_due() is not None  # repasse à l'heure prévue pour accepter
    assert any("faisable dans" in e["msg"] for e in bot.logs(30))


def test_a_donation_quest_that_cannot_be_done_in_time_is_not_accepted_and_rerolled_if_allowed(game_client, game):
    bot = game_client.app.state.bot
    _alliance_setup(bot, game, tokens=6, title="Faire don de technologies d’alliance : 9", hours=2, xp=200)
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("rien à faire") and _dq(game) == [] and bot.token_giver.hold_until == 0.0  # impossible : pas d'attente non plus
    bot.quest_settings.replace({"accept": ["alliance_technology_donations"], "reroll": ["alliance_technology_donations"]})
    game.set_daily([{"title": "Faire don de technologies d’alliance : 9", "status": "Disponible", "progress": 0, "goal": 9, "xp": 200, "echos": 1, "hours": 2}],
                   pool=["Terminer des fouilles : 2"])
    game_client.portal.call(bot.quest_pass.run_pass)
    assert _dq(game) == [("reroll", "Terminer des fouilles : 2")]  # la carte est actualisée au lieu d'être acceptée


def test_the_pass_gives_the_returned_tokens_to_an_active_donation_quest_then_stops_following_it(game_client, game):
    bot = game_client.app.state.bot
    _alliance_setup(bot, game, tokens=6)
    game_client.portal.call(bot.quest_pass.run_pass)  # acceptée, 6 donnés
    game.set_alliance(tokens=1)  # un jeton est revenu
    game_client.portal.call(bot.quest_pass.run_pass)
    assert _gifts(game) == [("Forge du Bastion", 6), ("Forge du Bastion", 1)]
    game.set_daily([{"title": DONS7, "status": "Réussie", "progress": 7, "goal": 7, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    game_client.portal.call(bot.quest_pass.run_pass)  # carte réussie : suivi abandonné, récompense récupérée
    assert bot.quest_plans.get() == [] and ("claim", DONS7) in [(a["verb"], a["title"]) for a in game.actions() if a["kind"] == "dquest"]


def test_donation_keeps_the_countdown_when_it_disappears_after_the_gift(game_client, game):
    bot = game_client.app.state.bot
    title = "Faire don de technologies d’alliance : 5"
    game.set_alliance(tokens=4, countdown="Prochain jeton dans : 51m", hide_empty_countdown=True)
    game.set_daily([{"title": title, "status": "Disponible", "progress": 0, "goal": 5, "xp": 200, "hours": 2}])
    bot.quest_settings.replace({"accept": ["alliance_technology_donations"], "reroll": []})
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("quêtes : 1 acceptée(s)")
    plan, = bot.quest_plans.get()
    assert plan["next_token_at"] - plan["accepted_at"] == pytest.approx(51 * 60, abs=5)
    assert bot.quest_pass.next_due() - time.time() <= 29 * 60

    game_client.portal.call(bot.quest_pass.run_pass)
    assert bot.quest_plans.get()[0]["next_token_at"] == plan["next_token_at"]
    assert any("aucun jeton d'alliance disponible" in entry["msg"] for entry in bot.logs(30))

    expires_at = time.time() + 8 * 60
    bot.quest_plans.update(title, expires_at=expires_at)
    assert bot.quest_pass.next_due() == expires_at - 120
    game.set_alliance(tokens=1)
    game_client.portal.call(bot.quest_pass.run_pass)
    assert _gifts(game) == [("Forge du Bastion", 4), ("Forge du Bastion", 1)]


def test_the_priority_decides_which_acceptable_card_comes_first_then_the_xp():
    from app.quest_settings import default_priority

    cards = [_card("Terminer des bâtiments : 2"), _card(FOUILLES)]
    cards[0]["xp"], cards[1]["xp"] = 700, 200
    board = _board(cards)
    accept, enabled = {"finish_buildings", "finish_excavations"}, {"constructions", "excavations"}
    assert decide(board, enabled, "", accept, set(), None, ["finish_excavations", "finish_buildings"]).title == FOUILLES  # la priorité d'abord
    assert decide(board, enabled, "", accept, set(), None, []).title == "Terminer des bâtiments : 2"  # sinon le plus d'XP
    assert default_priority()[0] == "alliance_technology_donations"


def test_margin_and_priority_are_saved_validated_and_kept(game_client):
    ok = game_client.put("/api/quests", json={"accept": [], "reroll": [], "margin_percent": 40, "priority": ["finish_excavations"]}, headers={"Origin": "http://testserver"})
    assert ok.status_code == 200
    saved = ok.json()["settings"]
    assert saved["margin_percent"] == 40 and saved["priority"][0] == "finish_excavations" and len(saved["priority"]) == 36  # les absents suivent
    again = game_client.put("/api/quests", json={"accept": ["finish_buildings"], "reroll": []}, headers={"Origin": "http://testserver"}).json()["settings"]
    assert again["margin_percent"] == 40 and again["priority"][0] == "finish_excavations"  # champs non envoyés : gardés
    assert game_client.put("/api/quests", json={"accept": [], "reroll": [], "margin_percent": 95}, headers={"Origin": "http://testserver"}).status_code == 422
    assert game_client.put("/api/quests", json={"accept": [], "reroll": [], "priority": ["inconnu"]}, headers={"Origin": "http://testserver"}).status_code == 422


def test_the_active_plans_survive_a_restart(tmp_path):
    from app.quest_plans import QuestPlans

    first = QuestPlans(str(tmp_path))
    first.add("alliance_technology_donations", DONS7, 7, 4)
    assert [p["title"] for p in QuestPlans(str(tmp_path)).get()] == [DONS7]
    first.drop(DONS7)
    assert QuestPlans(str(tmp_path)).get() == []


def test_the_planning_limits_the_time_the_bot_can_give_tokens():
    from datetime import datetime

    from app import planning
    from app.quest_plans import make_online, verdict

    settings = {"enabled": True, "offset_min": 0, "offset_max": 0, "days": {d: [{"start": "08:00", "end": "09:00"}] for d in planning.DAYS}}
    now = datetime(2026, 12, 14, 8, 30, tzinfo=planning.TIMEZONE)
    online = make_online(settings, now)
    assert online(0) and online(29) and not online(31) and online(24 * 60 - 30)  # plage de 8 h à 9 h, tous les jours
    assert make_online(settings, now, ignore_planning=True)(600) is True and make_online({"enabled": False}, now)(600) is True
    assert verdict(9, 480, 6, 120, online, 25)["verdict"] == "no"  # le bot n'est en plage que 30 min de plus : les 3 jetons suivants ne seraient pas donnés à temps
    assert verdict(6, 480, 6, 120, online, 25)["verdict"] == "accept"  # mais les 6 jetons en stock se donnent tout de suite


def test_the_simulation_reads_the_cards_and_the_tokens_but_clicks_nothing(game_client, game):
    bot = game_client.app.state.bot
    _alliance_setup(bot, game, tokens=2)
    res = game_client.post("/api/quests/simulate", headers={"Origin": "http://testserver"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["state"]["tokens"] == 2 and body["state"]["max"] == 6 and body["state"]["next_in"] == 100 and body["state"]["priority"] == "Forge du Bastion"
    assert [c["title"] for c in body["cards"]] == [DONS7] and body["cards"][0]["verdict"] == "wait" and body["cards"][0]["accept_in"] > 0
    assert body["margin_percent"] == 25 and body["ticked"] is True
    assert _dq(game) == [] and _gifts(game) == []  # aucun clic d'action
    assert bot.token_giver.hold_until == 0.0 and bot.quest_plans.get() == []  # ni pause des dons, ni suivi
    game.set_alliance(tokens=6)
    assert game_client.post("/api/quests/simulate", headers={"Origin": "http://testserver"}).json()["cards"][0]["verdict"] == "accept"
    assert _dq(game) == [] and _gifts(game) == []


def test_the_simulation_says_so_when_there_is_no_donation_card(game_client, game):
    game.set_daily([{"title": FOUILLES, "status": "Disponible", "progress": 0, "goal": 5, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    game.set_alliance(tokens=4)
    body = game_client.post("/api/quests/simulate", headers={"Origin": "http://testserver"}).json()
    assert body["cards"] == [] and "aucune carte de dons" in body["result"]
    assert body["state"]["tokens"] == 4 and body["state"]["next_in"] == 100  # l'état des jetons est lu quand même


def test_the_countdown_text_of_the_real_game_is_understood():
    from app.quest_plans import parse_countdown

    assert parse_countdown("1h 40m") == 100 and parse_countdown("45m 12s") == 46 and parse_countdown("30s") == 1 and parse_countdown("") is None


# --- Étape 2 : fouilles et explorations acceptées seulement si la capacité estimée suffit ---------------------------------------

def test_excavation_capacity_counts_cycles_running_excavations_the_delay_and_the_planning():
    from app.quest_fiches import excavation_capacity

    always = lambda m: True  # noqa: E731
    slots = [{"planet": "P", "index": 0, "duration": 3}, {"planet": "P", "index": 1, "duration": 3}]
    assert excavation_capacity(slots, [], 1000.0, 360, always).count == 4  # 2 Fouilles × 2 cycles de 3 h dans 6 h
    assert excavation_capacity(slots, [], 1000.0, 360, always).hours == 12.0
    assert excavation_capacity(slots, [], 1000.0, 359, always).count == 2  # un cycle de moins pour 1 minute de moins
    assert excavation_capacity(slots, [], 1000.0, 360, always, delay_min=30).count == 2  # délai de relance de 30 min : 2e cycle trop tard
    running = [{"planet": "P", "slot": 0, "duration": 3, "end": 1000.0 + 60 * 60}]  # Fouille 1 déjà partie, finit dans 1 h
    assert excavation_capacity(slots[:1], running, 1000.0, 360, always).count == 2  # elle finit à +60 min (compte), relance, finit à +240
    assert excavation_capacity(slots[:1], running, 1000.0, 50, always).count == 0  # ne finit pas dans la fenêtre
    assert excavation_capacity(slots, [], 1000.0, 400, lambda m: m >= 200).count == 2  # bot hors plage pendant 200 min : un seul cycle par Fouille


def test_exploration_capacity_is_bounded_by_free_places_the_daily_quota_and_the_duration():
    from app.quest_fiches import exploration_capacity

    always = lambda m: True  # noqa: E731
    assert exploration_capacity([(4, 1.0)], 0, 10, 0, 100, 240, always).count == 12  # 4 expéditions, 1 h + 2 min de relance : 3 tours dans 4 h
    assert exploration_capacity([(4, 1.0)], 8, 10, 0, 100, 240, always).count == 6  # 2 places libres seulement
    assert exploration_capacity([(4, 1.0)], 0, 10, 95, 100, 240, always).count == 5  # quota du jour : 5 restantes
    assert exploration_capacity([(2, 3.0)], 0, 10, 0, 100, 120, always).count == 0  # une exploration de 3 h ne finit pas en 2 h
    assert exploration_capacity([(2, 1.0)], 0, 10, 0, 100, 240, lambda m: False).count == 0  # bot jamais en plage


def test_a_fouilles_quest_is_accepted_only_when_the_set_excavations_can_finish_it_in_time(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "excavations")
    bot.quest_settings.replace({"accept": ["finish_excavations"], "reroll": []})
    cards = [{"title": "Terminer des fouilles : 10", "status": "Disponible", "progress": 0, "goal": 10, "xp": 400, "echos": 2, "hours": 8}]
    game.set_daily(cards, pool=[])
    _excavations(bot, planets=[{"name": "6-79-Egide", "copies": 1}], duration=6)  # 1 seule Fouille de 6 h : 1 terminée dans 6 h
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire") and _dq(game) == []
    assert any("pas faisable" in e["msg"] for e in bot.logs(30))
    _excavations(bot)  # 6 Fouilles de 3 h : 12 terminées dans 6 h (75 % de 8 h) : faisable
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("quêtes : 1 acceptée(s)")
    assert _dq(game) == [("accept", "Terminer des fouilles : 10")]
    assert any("faisable" in e["msg"] for e in bot.logs(40))


def test_a_fouilles_quest_is_not_accepted_when_the_feature_is_off_or_nothing_is_set(game_client, game):
    bot = game_client.app.state.bot
    bot.quest_settings.replace({"accept": ["finish_excavations"], "reroll": []})
    game.set_daily([{"title": "Terminer des fouilles : 2", "status": "Disponible", "progress": 0, "goal": 2, "xp": 200, "echos": 1, "hours": 2}], pool=[])
    _excavations(bot)
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # fonctionnalité Fouilles désactivée
    _enable(bot, "excavations")
    _excavations(bot, planets=[{"name": "6-79-Egide", "copies": 6}], duration=3)
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # 2 h × 75 % = 90 min : une Fouille de 3 h ne finit pas
    assert _dq(game) == []


def test_a_cumulated_hours_quest_counts_hours_not_excavations(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "excavations")
    bot.quest_settings.replace({"accept": ["finish_excavation_hours"], "reroll": []})
    _excavations(bot)  # 6 × 2 cycles de 3 h dans 6 h = 36 h cumulées
    game.set_daily([{"title": "Terminer des fouilles pour cumuler : 40 h", "status": "Disponible", "progress": 0, "goal": 40, "xp": 400, "echos": 2, "hours": 8}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # 36 h < 40 h
    game.set_daily([{"title": "Terminer des fouilles pour cumuler : 30 h", "status": "Disponible", "progress": 0, "goal": 30, "xp": 400, "echos": 2, "hours": 8}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("quêtes : 1 acceptée(s)")


def test_an_explorations_quest_needs_the_counters_and_enough_capacity(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "explorations")
    bot.quest_settings.replace({"accept": ["finish_explorations_all"], "reroll": []})
    bot.explorations._settings = {**bot.explorations.get(), "duration": 1, "copies": 2, "planets": []}  # réglage direct : le modèle du jeu n'est pas l'objet du test
    game.set_daily([{"title": "Terminer des explorations de tout type : 6", "status": "Disponible", "progress": 0, "goal": 6, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # compteurs jamais lus : prudence
    assert any("compteurs d'exploration pas encore lus" in e["msg"] for e in bot.logs(30))
    bot.explorer.last_counters = {"daily": [0, 100], "active": [0, 10]}
    planets = len(bot.explorer._all_planets())
    result = game_client.portal.call(bot.quest_pass.run_pass)
    # 2 expéditions par planète × planètes connues, 1 h + 2 min : 2 tours dans 3 h (75 % de 4 h) : accepté si ≥ 6
    assert (result.startswith("quêtes : 1 acceptée(s)")) == (planets * 2 * 2 >= 6), (planets, result)


def test_an_explorations_quest_follows_the_exploration_method(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "explorations")
    bot.quest_settings.replace({"accept": ["finish_explorations_fleet"], "reroll": []})
    bot.explorations._settings = {**bot.explorations.get(), "method": "PILLARS", "duration": 1, "copies": 10, "planets": []}
    bot.explorer.last_counters = {"daily": [0, 100], "active": [0, 100]}
    game.set_daily([{"title": "Terminer des explorations de flotte : 2", "status": "Disponible", "progress": 0, "goal": 2, "xp": 200, "echos": 1, "hours": 2}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # les Piliers ne font pas une quête « de flotte »
    assert _dq(game) == []


# --- Étape 3 : forages, constructions, recherches : seules les fins connues comptent ------------------------------------------------

def test_known_ends_are_counted_only_inside_the_window():
    from app.quest_fiches import ends_capacity

    now = 1000.0
    assert ends_capacity([now + 600, now + 3000, now - 10, now + 100000], now, 60).count == 2  # +10 min et +50 min ; passée et trop lointaine : non
    assert ends_capacity([], now, 600).count == 0


def test_a_forages_quest_counts_the_forages_coming_home_in_time(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "minings")
    bot.quest_settings.replace({"accept": ["finish_mining_operations"], "reroll": []})
    now = time.time()
    bot.minings.set_tracked([
        {"planet": "P", "site": "A1", "resource": "fer", "phase": "retour", "end": now + 1800, "ready": now + 1900, "delay": 100.0},
        {"planet": "P", "site": "A2", "resource": "fer", "phase": "retour", "end": now + 3000, "ready": now + 3100, "delay": 100.0},
        {"planet": "P", "site": "A3", "resource": "fer", "phase": "extraction", "end": None, "ready": None, "delay": 100.0}])  # fin inconnue : non comptée
    game.set_daily([{"title": "Terminer des forages orbitaux jusqu’à soute pleine ou épuisement de la planète : 3", "status": "Disponible", "progress": 0, "goal": 3,
                     "xp": 400, "echos": 2, "hours": 4}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # 2 forages de retour à temps pour 3 demandés
    game.set_daily([{"title": "Terminer des forages orbitaux jusqu’à soute pleine ou épuisement de la planète : 2", "status": "Disponible", "progress": 0, "goal": 2,
                     "xp": 400, "echos": 2, "hours": 4}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("quêtes : 1 acceptée(s)")


def test_a_constructions_quest_counts_the_planet_queues_ending_in_time(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "constructions")
    bot.quest_settings.replace({"accept": ["finish_buildings"], "reroll": []})
    now = time.time()
    bot.builder._states = {"P1": {"end": now + 1200, "wait": None, "loop": False}, "P2": {"end": now + 2400, "wait": None, "loop": False},
                           "P3": {"end": now + 50000, "wait": None, "loop": False}, "P4": {"end": None, "wait": None, "loop": False}}
    game.set_daily([{"title": "Terminer des bâtiments : 3", "status": "Disponible", "progress": 0, "goal": 3, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # 2 files finissent dans 3 h (75 % de 4 h) pour 3 demandés
    game.set_daily([{"title": "Terminer des bâtiments : 2", "status": "Disponible", "progress": 0, "goal": 2, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("quêtes : 1 acceptée(s)")


def test_a_technologies_quest_needs_the_running_research_to_end_in_time(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "researches")
    bot.quest_settings.replace({"accept": ["finish_technologies"], "reroll": []})
    game.set_daily([{"title": "Terminer des technologies : 1", "status": "Disponible", "progress": 0, "goal": 1, "xp": 200, "echos": 1, "hours": 2}], pool=[])
    bot.researcher._queue_end = None
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")  # aucune recherche suivie
    bot.researcher._queue_end = time.time() + 5000  # finit dans 83 min : dans les 90 min (75 % de 2 h)
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("quêtes : 1 acceptée(s)")


# --- Étape 4 : points en pourcentage, mesurés avant d'être acceptés ---------------------------------------------------------------

BAT2 = "Augmenter vos points de bâtiments de 2 %"
BAT4 = "Augmenter vos points de bâtiments de 4 %"
BAT6 = "Augmenter vos points de bâtiments de 6 %"


def _points_card(title, xp, hours, status="Disponible", progress=0, goal=100):
    return {"title": title, "status": status, "progress": progress, "goal": goal, "xp": xp, "echos": xp // 200, "hours": hours}


def test_points_verdict_learns_with_the_smallest_card_then_follows_the_measure():
    from app.quest_points import judge_points

    assert judge_points(2, 120, 25, None, [], 200, True)["verdict"] == "accept"  # apprentissage : la plus petite carte
    assert judge_points(4, 240, 25, None, [], 400, True)["verdict"] == "no"  # pas assez de mesures pour une carte plus grosse
    assert judge_points(2, 120, 25, None, [], 200, False)["verdict"] == "no"  # une mesure est déjà en cours pour cette catégorie
    assert judge_points(2, 120, 25, 50000.0, [1000.0, 1200.0], 200, True)["verdict"] == "accept"  # 2 mesures seulement : encore l'apprentissage
    rates = [900.0, 1000.0, 1200.0]  # médiane 1000 points/h, base 50 000
    assert judge_points(4, 240, 25, 50000.0, rates, 400, True)["verdict"] == "accept"  # besoin 2 000 ; capacité 1000 × 4 h × 75 % = 3 000
    assert judge_points(6, 120, 25, 50000.0, rates, 700, True)["verdict"] == "no"  # besoin 3 000 ; capacité 1 500
    assert "pas faisable" in judge_points(6, 120, 25, 50000.0, rates, 700, True)["reason"]


def test_the_ledger_measures_the_base_and_the_speed_from_the_progress_of_an_accepted_card(tmp_path):
    from app.quest_points import PointsLedger

    ledger = PointsLedger(str(tmp_path))
    ledger.observe("gain_building_points", 4, 0, 2000, 0.0)  # carte acceptée : 4 % = 2 000 points, donc base 50 000
    assert ledger.state("gain_building_points")["base"] == 50000.0 and ledger.state("gain_building_points")["rates"] == []
    ledger.observe("gain_building_points", 4, 300, 2000, 300.0)  # trop proche : pas de vitesse
    assert ledger.state("gain_building_points")["rates"] == []
    ledger.observe("gain_building_points", 4, 1000, 2000, 3600.0)  # +1 000 points en 1 h : 1 000 points/h
    assert ledger.state("gain_building_points")["rates"] == [1000.0]
    ledger.completed("gain_building_points", 2000, 0.0, 7200.0)  # réussie en 2 h : au moins 1 000 points/h
    assert ledger.state("gain_building_points")["rates"] == [1000.0, 1000.0]
    again = PointsLedger(str(tmp_path)).state("gain_building_points")  # gardé après redémarrage
    assert again["base"] == 50000.0 and again["rates"] == [1000.0, 1000.0]


def test_without_measure_only_the_smallest_points_card_is_accepted_and_measured(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "constructions")
    bot.quest_settings.replace({"accept": ["gain_building_points"], "reroll": []})
    game.set_daily([_points_card(BAT4, 400, 4), _points_card(BAT2, 200, 2)], pool=[])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("quêtes : 1 acceptée(s)"), result
    assert _dq(game) == [("accept", BAT2)]  # la carte verte seulement
    plan = bot.quest_plans.get()[0]
    assert plan["key"] == "gain_building_points" and plan["pct"] == 2.0
    assert bot.quest_pass.next_due() is not None  # repasse pour mesurer


def test_a_second_learning_card_is_not_accepted_while_one_is_being_measured(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "constructions")
    bot.quest_settings.replace({"accept": ["gain_building_points"], "reroll": []})
    bot.quest_plans.add("gain_building_points", BAT2, 0, 2, pct=2.0, next_check_at=time.time() + 100)
    game.set_daily([_points_card(BAT2, 200, 2, status="Active", progress=10, goal=1000), _points_card("Augmenter vos points de bâtiments de 2 %", 200, 2)], pool=[])
    game_client.portal.call(bot.quest_pass.run_pass)
    assert [a for a in _dq(game) if a[0] == "accept"] == []
    state = bot.quest_points.state("gain_building_points")
    assert state["base"] == 50000.0  # 1 000 points = 2 % : la progression de la carte active a servi à mesurer la base


def test_with_enough_measures_the_cards_are_judged_on_the_measured_speed(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "constructions")
    bot.quest_settings.replace({"accept": ["gain_building_points"], "reroll": []})
    for n, (value, at) in enumerate([(0, 0), (1000, 3600), (2200, 7200), (3100, 10800)]):
        bot.quest_points.observe("gain_building_points", 4, value, 2000, float(at))
    assert len(bot.quest_points.state("gain_building_points")["rates"]) == 3
    game.set_daily([_points_card(BAT6, 700, 2), _points_card(BAT4, 400, 4)], pool=[])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("quêtes : 1 acceptée(s)"), result
    assert _dq(game) == [("accept", BAT4)]  # 4 % en 4 h : faisable ; 6 % en 2 h : non
    assert any("pas faisable" in e["msg"] for e in bot.logs(40))


def test_a_succeeded_points_quest_ends_the_measure_and_adds_its_speed(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "constructions")
    bot.quest_settings.replace({"accept": ["gain_building_points"], "reroll": []})
    plan = bot.quest_plans.add("gain_building_points", BAT4, 0, 4, pct=4.0, next_check_at=time.time() + 100)
    bot.quest_plans.update(BAT4, accepted_at=time.time() - 7200)  # acceptée il y a 2 h
    game.set_daily([_points_card(BAT4, 400, 4, status="Réussie", progress=2000, goal=2000)], pool=[])
    game_client.portal.call(bot.quest_pass.run_pass)
    assert bot.quest_plans.get() == []
    state = bot.quest_points.state("gain_building_points")
    assert state["base"] == 50000.0 and state["rates"] and 900 <= state["rates"][-1] <= 1100  # 2 000 points en 2 h


def test_defense_and_devices_points_are_never_gated_by_the_measure():
    from app.quest_points import POINTS_KEYS

    assert POINTS_KEYS == {"gain_building_points", "gain_technology_points", "gain_population_points", "gain_ship_component_points"}


# --- Constats sur Asterion (12/12) : gains en % de valeur jamais acceptés, titre d'une carte de points qui change, carte active reprise -----------

def test_exploration_gains_need_at_least_75_percent_of_the_daily_exploration_quota():
    from app.quest_catalog import EXPLORATION_GAINS, NEVER_ACCEPTED
    from app.quest_fiches import gains_verdict

    assert EXPLORATION_GAINS == {"gain_exploration_value_all", "gain_exploration_value_pillars", "gain_exploration_value_fleet"}
    assert not EXPLORATION_GAINS.intersection(NEVER_ACCEPTED)
    assert gains_verdict(0, 20, 0.75)["verdict"] == "accept"  # début de journée : tout le quota
    assert gains_verdict(5, 20, 0.75)["verdict"] == "accept"  # 15/20 restantes = 75 % : juste assez
    assert gains_verdict(6, 20, 0.75)["verdict"] == "no" and "trop tard" in gains_verdict(6, 20, 0.75)["reason"]  # 14/20 = 70 %
    assert gains_verdict(0, 0, 0.75)["verdict"] == "no"  # quota illisible
    gain = "Obtenir des gains en exploration des Piliers pour 0,625 % de vos points en valeur de Fer"
    board = _board([_card(gain)])
    assert decide(board, {"explorations"}, "PILLARS", {"gain_exploration_value_pillars"}, set(), {gain: "no"}, []) is None
    assert decide(board, {"explorations"}, "PILLARS", {"gain_exploration_value_pillars"}, set(), {gain: "accept"}, []).verb == "Accepter"
    assert decide(board, {"explorations"}, "FLEET", {"gain_exploration_value_pillars"}, set(), {gain: "accept"}, []) is None  # mauvais moyen
    assert decide(board, {"explorations"}, "PILLARS", set(), {"gain_exploration_value_pillars"}, {}, []).verb == "Actualiser"


def test_the_api_marks_the_random_gain_types(game_client):
    types = {t["key"]: t for t in game_client.get("/api/quests").json()["types"]}
    assert types["gain_exploration_value_pillars"]["random_gain"] is True and types["gain_exploration_value_pillars"]["never_accepted"] is False
    assert types["finish_excavations"]["random_gain"] is False


def test_the_plan_of_a_points_quest_is_created_even_though_the_game_renames_the_card_once_accepted(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "constructions")
    bot.quest_settings.replace({"accept": ["gain_building_points"], "reroll": []})
    card = _points_card(BAT2, 200, 2, goal=1000)
    card["title_after"] = "Augmenter vos points de bâtiments : 1 000"  # le vrai jeu remplace « de 2 % » par la valeur calculée
    game.set_daily([card], pool=[])
    result = game_client.portal.call(bot.quest_pass.run_pass)
    assert result.startswith("quêtes : 1 acceptée(s)"), result
    plans = bot.quest_plans.get()
    assert len(plans) == 1 and plans[0]["key"] == "gain_building_points" and plans[0]["pct"] == 2.0
    game_client.portal.call(bot.quest_pass.run_pass)  # la carte (renommée, active) est retrouvée par son type : mesure de la base
    assert bot.quest_points.state("gain_building_points")["base"] == 50000.0


def test_an_active_points_card_without_follow_up_is_taken_over_from_the_survey(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "constructions")
    bot.quest_seen.record([{"title": BAT2, "xp": 200, "echos": 1, "duration": "2 h"}])  # le relevé a vu un seul pourcentage pour ce niveau
    game.set_daily([_points_card("Augmenter vos points de bâtiments : 1 000", 200, 2, status="Active", progress=40, goal=1000)], pool=[])
    game_client.portal.call(bot.quest_pass.run_pass)
    plans = bot.quest_plans.get()
    assert len(plans) == 1 and plans[0]["pct"] == 2.0
    assert bot.quest_points.state("gain_building_points")["base"] == 50000.0
    # deux pourcentages différents vus pour ce niveau : on ne devine pas
    other = type(bot.quest_plans)(None)
    bot.quest_plans.drop(plans[0]["title"])
    bot.quest_seen.record([{"title": "Augmenter vos points de bâtiments de 3 %", "xp": 200, "echos": 1, "duration": "2 h"}])
    game_client.portal.call(bot.quest_pass.run_pass)
    assert bot.quest_plans.get() == [] and other.get() == []


def test_the_api_exposes_the_points_measures_of_the_instance(game_client):
    bot = game_client.app.state.bot
    assert game_client.get("/api/quests").json()["points"] == {}
    bot.quest_points.observe("gain_building_points", 4, 0, 2000, 0.0)
    bot.quest_points.observe("gain_building_points", 4, 1000, 2000, 3600.0)
    measure = game_client.get("/api/quests").json()["points"]["gain_building_points"]
    assert measure["base"] == 50000.0 and measure["rates"] == [1000.0]


def test_a_failed_write_of_the_survey_is_reported_once_and_cleared_when_it_works_again(tmp_path, monkeypatch):
    import os

    from app import quest_seen
    from app.quest_seen import QuestSeen

    told: list[str] = []
    seen = QuestSeen(str(tmp_path), told.append)
    card = [{"title": "Terminer des fouilles : 6", "xp": 400, "echos": 2, "duration": "4 h"}]
    real_replace = os.replace
    monkeypatch.setattr(quest_seen.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("No space left on device")))
    seen.record(card)
    seen.record(card)  # même panne : pas de deuxième alerte
    assert len(told) == 1 and "quest_seen.json" in told[0] and "No space left on device" in told[0]
    assert seen.write_error == told[0] and not list(tmp_path.glob(".quest*"))  # aucun fichier temporaire abandonné
    monkeypatch.setattr(quest_seen.os, "replace", real_replace)
    seen.record(card)
    assert seen.write_error == "" and QuestSeen(str(tmp_path)).get()["finish_excavations"]["400"]["objectives"] == ["6"]


def test_a_failed_write_of_the_scan_day_is_reported(tmp_path, monkeypatch):
    from app import quest_seen
    from app.quest_seen import QuestScanDay

    told: list[str] = []
    day = QuestScanDay(str(tmp_path), told.append)
    monkeypatch.setattr(quest_seen.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("Read-only file system")))
    day.mark_today()
    assert len(told) == 1 and "quest_auto.json" in told[0] and day.write_error == told[0]


def test_the_quests_page_reports_a_write_error_and_the_bot_logs_it(game_client):
    bot = game_client.app.state.bot
    bot._quest_write_failed("Quêtes : impossible d'écrire « quest_seen.json » sur le disque (test).")
    bot.quest_seen.write_error = "Quêtes : impossible d'écrire « quest_seen.json » sur le disque (test)."
    assert "quest_seen.json" in game_client.get("/api/quests").json()["write_error"]
    assert any(e["kind"] == "attention" and "quest_seen.json" in e["msg"] for e in bot.logs())
    bot.quest_seen.write_error = ""
    assert game_client.get("/api/quests").json()["write_error"] == ""


# --- Liste du joueur du 15/12 : combats, constructions, recherches, explorations, production ---------------------------------------

def test_the_declared_list_of_15_december_is_recorded_as_given():
    values = DECLARED_OBJECTIVES
    for key in ("destroy_pve_value", "destroy_pvp_value", "loot_pve_value", "loot_pvp_value", "recycle_pve_value", "recycle_pvp_value"):
        assert [values[key][c] for c in ("Vert", "Bleu", "Violet")] == ["pour 0,5 % de vos points en valeur de Fer", "pour 1,5 % de vos points en valeur de Fer",
                                                                     "pour 3 % de vos points en valeur de Fer"]
    for key in ("perform_pve_attacks", "perform_pvp_attacks"):
        assert values[key] == {"Vert": "3", "Bleu": "6", "Violet": "9"}
    assert values["finish_buildings"] == {"Vert": "5", "Bleu": "15", "Violet": "30"}
    assert values["finish_technologies"] == {"Vert": "1", "Bleu": "3", "Violet": "5"}
    for key in ("finish_explorations_fleet", "finish_explorations_pillars"):
        assert values[key] == {"Vert": "5", "Bleu": "10", "Violet": "20"}
    for key in ("gain_exploration_value_all", "gain_exploration_value_fleet", "gain_exploration_value_pillars"):
        assert [values[key][c] for c in ("Vert", "Bleu", "Violet")] == ["pour 0,125 % de vos points en valeur de Fer", "pour 0,25 % de vos points en valeur de Fer",
                                                                      "pour 0,625 % de vos points en valeur de Fer"]
    assert set(values) <= {t.key for t in QUEST_TYPES}


def test_the_new_declared_percents_are_compared_by_number_with_what_the_bot_saw():
    seen = {"loot_pvp_value": {"200": {"objectives": ["pour 0,5 % de vos points en valeur de Fer"]}, "700": {"objectives": ["pour 5 % de vos points en valeur de Fer"]}},
            "gain_exploration_value_pillars": {"700": {"objectives": ["pour 0,625 % de vos points en valeur de Fer"]}, "400": {"objectives": ["pour 0,25 % de vos points en valeur de Fer"]}}}
    view = declared_view(seen)
    assert view["loot_pvp_value"]["Vert"]["status"] == "confirmé" and view["loot_pvp_value"]["Bleu"]["status"] == "à vérifier"
    assert view["loot_pvp_value"]["Violet"]["status"] == "différent"  # 5 % vu, 3 % indiqué
    assert view["gain_exploration_value_pillars"]["Violet"]["status"] == "confirmé" and view["gain_exploration_value_pillars"]["Bleu"]["status"] == "confirmé"
    assert view["gain_exploration_value_pillars"]["Vert"]["status"] == "à vérifier"


# --- Réorganisation : choix par XP, niveaux décochés, aperçu ---------------------------------------------------------------------

def _xp_card(title, xp):
    card = _card(title)
    card["xp"] = xp
    return card


def test_by_default_the_card_that_gives_the_most_xp_is_chosen_whatever_the_theme_rank():
    board = _board([_xp_card("Terminer des bâtiments : 5", 200), _xp_card("Terminer des fouilles : 12", 700)])
    accept, enabled = {"finish_buildings", "finish_excavations"}, {"constructions", "excavations"}
    prio = ["finish_buildings", "finish_excavations"]  # bâtiments classés 1er, fouilles 2e
    assert decide(board, enabled, "", accept, set(), None, prio, {}, "xp").title == "Terminer des fouilles : 12"  # 700 XP avant 200 XP
    assert decide(board, enabled, "", accept, set(), None, prio, {}, "theme").title == "Terminer des bâtiments : 5"  # ordre des thèmes d'abord
    tie = _board([_xp_card("Terminer des fouilles : 2", 200), _xp_card("Terminer des bâtiments : 5", 200)])
    assert decide(tie, enabled, "", accept, set(), None, prio, {}, "xp").title == "Terminer des bâtiments : 5"  # égalité d'XP : ordre des thèmes


def test_an_unticked_level_is_never_accepted_while_the_other_levels_of_the_type_are():
    board = _board([_xp_card("Terminer des fouilles : 12", 700), _xp_card("Terminer des fouilles : 6", 400)])
    accept, enabled = {"finish_excavations"}, {"excavations"}
    action = decide(board, enabled, "", accept, set(), None, [], {"finish_excavations": ["Violet"]}, "xp")
    assert action.title == "Terminer des fouilles : 6"  # le violet est décoché : le bleu passe
    assert decide(board, enabled, "", accept, set(), None, [], {"finish_excavations": ["Violet", "Bleu"]}, "xp") is None


def test_the_preview_orders_the_cards_and_explains_what_the_settings_do_with_each():
    from app.quests import preview

    cards = [{"title": "Terminer des bâtiments : 5", "status": "Disponible", "xp": 200}, {"title": "Mener des attaques PvP : 3", "status": "Disponible", "xp": 200},
             {"title": "Terminer des fouilles : 12", "status": "Disponible", "xp": 700}, {"title": "Terminer des fouilles : 6", "status": "Active", "xp": 400},
             {"title": "Terminer des fouilles : 2", "status": "Disponible", "xp": 200}]
    rows = preview(cards, {"finish_buildings", "finish_excavations"}, {"perform_pvp_attacks"}, ["finish_buildings", "finish_excavations"], {"finish_excavations": ["Vert"]}, "xp")
    assert [r["title"] for r in rows[:2]] == ["Terminer des fouilles : 12", "Terminer des bâtiments : 5"]  # les candidates d'abord, le plus d'XP en tête
    assert rows[0]["state"] == "candidate" and rows[0]["level"] == "Violet" and len(rows) == 4  # la carte active n'apparaît pas : seules les disponibles
    other = {r["title"]: r for r in rows[2:]}
    assert other["Mener des attaques PvP : 3"]["why"].endswith("actualisée") and "pas automatisée" in other["Mener des attaques PvP : 3"]["why"]
    assert "niveau vert décoché" in other["Terminer des fouilles : 2"]["why"] and other["Terminer des fouilles : 2"]["why"].endswith("laissée telle quelle")
    assert [r["title"] for r in preview(cards, {"finish_buildings", "finish_excavations"}, set(), ["finish_buildings", "finish_excavations"], {}, "theme")][:2] == [
        "Terminer des bâtiments : 5", "Terminer des fouilles : 12"]


def test_levels_off_and_order_mode_are_saved_validated_and_kept(game_client):
    h = {"Origin": "http://testserver"}
    ok = game_client.put("/api/quests", json={"accept": ["finish_excavations"], "reroll": [], "levels_off": {"finish_excavations": ["Violet"]}, "order_mode": "theme"}, headers=h)
    assert ok.status_code == 200 and ok.json()["settings"]["levels_off"] == {"finish_excavations": ["Violet"]} and ok.json()["settings"]["order_mode"] == "theme"
    again = game_client.put("/api/quests", json={"accept": ["finish_excavations"], "reroll": []}, headers=h).json()["settings"]
    assert again["levels_off"] == {"finish_excavations": ["Violet"]} and again["order_mode"] == "theme"  # champs non envoyés : gardés
    assert game_client.put("/api/quests", json={"accept": [], "reroll": [], "levels_off": {"finish_excavations": ["Rouge"]}}, headers=h).status_code == 422
    assert game_client.put("/api/quests", json={"accept": [], "reroll": [], "order_mode": "hasard"}, headers=h).status_code == 422
    assert game_client.get("/api/quests").json()["preview"] == []  # aucun relevé : aucune carte à montrer


def test_a_pass_chooses_the_card_with_the_most_xp_and_skips_an_unticked_level(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "excavations")
    _excavations(bot)
    bot.quest_settings.replace({"accept": ["finish_excavations"], "reroll": [], "levels_off": {"finish_excavations": ["Violet"]}, "order_mode": "xp"})
    game.set_daily([{"title": "Terminer des fouilles : 2", "status": "Disponible", "progress": 0, "goal": 2, "xp": 200, "echos": 1, "hours": 2},
                    {"title": "Terminer des fouilles : 12", "status": "Disponible", "progress": 0, "goal": 12, "xp": 700, "echos": 3, "hours": 8},
                    {"title": "Terminer des fouilles : 6", "status": "Disponible", "progress": 0, "goal": 6, "xp": 400, "echos": 2, "hours": 4}], pool=[])
    game_client.portal.call(bot.quest_pass.run_pass)
    accepted = [t for v, t in _dq(game) if v == "accept"]
    assert accepted[0] == "Terminer des fouilles : 6" and "Terminer des fouilles : 12" not in accepted  # bleu (400) avant vert (200) ; violet décoché



def test_a_pass_accepts_an_exploration_gain_only_early_in_the_day(game_client, game):
    bot = game_client.app.state.bot
    _enable(bot, "explorations")
    bot.explorations._settings = {**bot.explorations.get(), "method": "PILLARS", "duration": 1, "copies": 2, "planets": []}
    bot.quest_settings.replace({"accept": ["gain_exploration_value_pillars"], "reroll": []})
    gain = "Obtenir des gains en exploration des Piliers pour 0,625 % de vos points en valeur de Fer"
    game.set_daily([{"title": gain, "status": "Disponible", "progress": 0, "goal": 1, "xp": 700, "echos": 3, "hours": 8}], pool=[])
    bot.explorer.last_counters = {"daily": [8, 20], "active": [0, 10]}  # 12/20 restantes = 60 %
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("rien à faire")
    assert any("trop tard dans la journée" in e["msg"] for e in bot.logs(30))
    bot.explorer.last_counters = {"daily": [2, 20], "active": [0, 10]}  # 18/20 = 90 %
    assert game_client.portal.call(bot.quest_pass.run_pass).startswith("quêtes : 1 acceptée(s)")

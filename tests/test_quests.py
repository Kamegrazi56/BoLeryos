"""Quêtes quotidiennes : règle de décision (pure) puis passage complet sur le faux jeu."""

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
    assert doable("Produire des vaisseaux / des composants : 3", {"components"}, "PILLARS")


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


# --- Cases « Accepter » / « Actualiser » par type ---------------------------------------------------------------------------

def test_defaults_reproduce_the_old_behaviour_accept_what_the_bot_fills_reroll_the_rest():
    base = defaults()
    assert set(base["accept"]) == {t.key for t in QUEST_TYPES if t.features}
    assert set(base["reroll"]) == {t.key for t in QUEST_TYPES if not t.features}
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
    assert set(body["settings"]["accept"]) == {t.key for t in QUEST_TYPES if t.features}
    fouilles = next(t for t in body["types"] if t["key"] == "finish_excavations")
    assert fouilles["features"] == [{"id": "excavations", "label": "Fouilles"}]
    assert next(t for t in body["types"] if t["key"] == "finish_explorations_pillars")["method"] == "PILLARS"
    assert next(t for t in body["types"] if t["key"] == "perform_pvp_attacks")["features"] == []


def test_api_saves_the_boxes_and_refuses_unknown_types(game_client):
    ok = game_client.put("/api/quests", json={"accept": ["finish_excavations"], "reroll": ["spend_echos"]}, headers={"Origin": "http://testserver"})
    assert ok.status_code == 200 and ok.json()["customized"] is True
    assert game_client.get("/api/quests").json()["settings"] == {"accept": ["finish_excavations"], "reroll": ["spend_echos"]}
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
    assert DECLARED_OBJECTIVES["finish_excavation_hours"] == {"Bleu": "46 h"} and DECLARED_OBJECTIVES["finish_excavations"] == {"Violet": "12"}
    assert DECLARED_OBJECTIVES["finish_mining_operations"] == {"Bleu": "4"}
    for key in ("produce_defenses", "produce_population_units", "produce_ships_components", "produce_special_devices"):
        assert DECLARED_OBJECTIVES[key] == {"Vert": "200", "Bleu": "2 000", "Violet": "5 000"}
    for key in ("gain_building_points", "gain_technology_points", "gain_population_points", "gain_ship_component_points", "gain_defense_points", "gain_device_points"):
        assert DECLARED_OBJECTIVES[key] == {"Vert": "2 %", "Bleu": "4 %", "Violet": "6 %"}
    assert set(DECLARED_OBJECTIVES) <= {t.key for t in QUEST_TYPES}  # que des types existants
    assert "spend_astrium" not in DECLARED_OBJECTIVES  # « pour les autres je ne sais pas » : rien d'inventé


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

"""Sécurité des hangars (GRAZI-262) : ni transport ni construction quand un hangar ne peut pas contenir le coût d'une ressource."""

import pytest

from app import hangars

CONCORDE, EGIDE = "8-50-Concorde", "6-79-Egide"
# Concorde (58 M de Fer, 22,36 M de Cristal) paie ce niveau 30 (53,7 M de Fer, 21,5 M de Cristal).
CENTRALE_CONCORDE = {"building": "centrale-energetique", "level": 30, "planet": CONCORDE}
# Concorde ne peut pas payer ce niveau 41 : il manque du Fer et du Cristal, d'où un transport depuis Egide.
MINE_CONCORDE = {"building": "mine-de-fer", "level": 41, "planet": CONCORDE}
TRANSPORT = {"enabled": True, "donors": [EGIDE], "method": "PILLARS", "ships": [], "margin": 0}


def _bot(client):
    return client.app.state.bot


def _run(client):
    return client.portal.call(_bot(client).builder.run_pass)


def _prepare(client, line, transport=False):
    assert len(client.post("/api/planets/scan").json()["planets"]) == 3
    assert client.put("/api/constructions", json={"planets": [], "queue": [line]}).status_code == 200
    if transport:
        assert client.put("/api/transport", json=TRANSPORT).status_code == 200


def _built(game):
    return [(a["planet"], a["name"], a["level_after"]) for a in game.actions() if a["kind"] == "building"]


def _sent(game):
    return [a for a in game.actions() if a["kind"] == "transport"]


def _journal(client):
    return " ".join(e["msg"] for e in client.get("/api/events").json())


# ------------------------------------------------------------------------------ lecture et calcul
@pytest.mark.parametrize("raw,value", [("16 281 600 cap.", 16281600.0), ("4 070 400 cap.", 4070400.0), (" 5 427 200 ", 5427200.0)])
def test_the_capacity_is_read_from_the_games_label(raw, value):
    assert hangars.parse_capacity(raw) == value


@pytest.mark.parametrize("raw", [None, "", "cap.", "beaucoup cap."])
def test_an_unreadable_capacity_is_never_guessed(raw):
    assert hangars.parse_capacity(raw) is None


def test_only_the_resources_whose_capacity_is_below_the_cost_are_blocked():
    costs = {"Fer": 5_000_000.0, "Cristal": 1_000_000.0, "Éther": None}
    assert hangars.too_small(costs, {"Fer": 4_070_400.0, "Cristal": 2_713_600.0}) == {"Fer": (5_000_000.0, 4_070_400.0)}
    assert hangars.too_small(costs, {"Fer": 5_000_000.0}) == {}  # capacité égale au coût : le stock peut le contenir
    assert hangars.too_small(costs, {}) == {}  # capacité inconnue : on ne bloque pas


def test_the_sentence_names_the_hangar_to_upgrade():
    text = hangars.describe({"Fer": (5_000_000.0, 4_070_400.0)})
    assert "Fer" in text and "4 070 400" in text and "5 000 000" in text and "Hangar de Fer" in text


def test_capacities_are_found_by_planet_name_and_empty_reads_are_none():
    read = {"8-50-concorde": {"Fer": "1 000 cap.", "Cristal": "illisible"}}
    assert hangars.capacities_of(read, CONCORDE) == {"Fer": 1000.0}
    assert hangars.capacities_of(read, EGIDE) is None and hangars.capacities_of(None, CONCORDE) is None


# ------------------------------------------------------------------------------ construction
def test_a_construction_is_not_launched_when_a_hangar_is_below_its_cost(game_client, game):
    _prepare(game_client, CENTRALE_CONCORDE)
    game.set_caps(0, Fer=10e6)  # coût : 53,7 M de Fer
    game_client.portal.call(_bot(game_client)._page.reload)
    summary = _run(game_client)
    assert _built(game) == [] and "0 construction(s)" in summary
    assert "Hangar de Fer" in _journal(game_client)


def test_the_blocked_planet_is_kept_for_a_later_visit_and_the_sentence_is_written_once(game_client, game):
    _prepare(game_client, CENTRALE_CONCORDE)
    game.set_caps(0, Fer=10e6)
    game_client.portal.call(_bot(game_client)._page.reload)
    _run(game_client)
    assert _bot(game_client).builder.needs_loop()  # le minuteur du joueur sert de contrôle : le hangar peut être amélioré entre-temps
    _bot(game_client).builder._states.clear()
    _run(game_client)
    assert _journal(game_client).count("Hangar de Fer à améliorer") == 1


def test_the_construction_goes_once_the_hangar_is_big_enough(game_client, game):
    _prepare(game_client, CENTRALE_CONCORDE)
    game.set_caps(0, Fer=10e6)
    game_client.portal.call(_bot(game_client)._page.reload)
    _run(game_client)
    game.set_caps(0, Fer=100e6)
    game_client.portal.call(_bot(game_client)._page.reload)
    _bot(game_client).builder._states.clear()
    _run(game_client)
    assert _built(game) == [(CONCORDE, "Centrale Énergétique", 28)]


def test_a_capacity_equal_to_the_cost_does_not_block(game_client, game):
    _prepare(game_client, CENTRALE_CONCORDE)
    game.set_caps(0, Fer=1e12, Cristal=1e12)
    game_client.portal.call(_bot(game_client)._page.reload)
    _run(game_client)
    assert len(_built(game)) == 1


def test_with_the_order_mode_a_blocked_line_does_not_let_the_next_one_pass(game_client, game):
    assert len(game_client.post("/api/planets/scan").json()["planets"]) == 3
    queue = [{"building": "centrale-energetique", "level": 30, "planet": CONCORDE}, {"building": "mine-de-fer", "level": 41, "planet": CONCORDE}]
    assert game_client.put("/api/constructions", json={"planets": [], "queue": queue, "modes": {CONCORDE: "order"}}).status_code == 200
    game.set_caps(0, Fer=10e6)
    game_client.portal.call(_bot(game_client)._page.reload)
    _run(game_client)
    assert _built(game) == []


def test_an_unreadable_capacity_blocks_nothing_and_is_said_once(game_client, game):
    _prepare(game_client, CENTRALE_CONCORDE)
    game.reset(no_caps=True)
    game_client.portal.call(_bot(game_client)._page.reload)
    _run(game_client)
    assert len(_built(game)) == 1
    assert _journal(game_client).count("capacité des hangars illisible") == 1


# ------------------------------------------------------------------------------ transport
def test_nothing_is_transported_when_the_hangar_cannot_hold_the_cost(game_client, game):
    _prepare(game_client, MINE_CONCORDE, transport=True)  # coût : 201,8 M de Fer, Concorde n'en a que 58 M
    game.set_caps(0, Fer=100e6)
    game_client.portal.call(_bot(game_client)._page.reload)
    _run(game_client)
    assert _sent(game) == [] and _built(game) == []
    assert "Hangar de Fer" in _journal(game_client)


def test_the_transport_still_goes_when_the_hangar_is_big_enough(game_client, game):
    _prepare(game_client, MINE_CONCORDE, transport=True)
    _run(game_client)
    assert len(_sent(game)) == 1 and _built(game) == [(CONCORDE, "Mine de Fer", 41)]


def test_the_header_stocks_are_not_mixed_up_with_the_planet_list_of_the_utilities(game_client, game):
    """La liste des planètes (fermée mais présente dans la page) répète « FER : n » pour chaque planète : seule l'en-tête compte."""
    assert len(game_client.post("/api/planets/scan").json()["planets"]) == 3
    stocks = game_client.portal.call(_bot(game_client).builder._stocks)
    assert abs(stocks["Fer"] - 58.0e6) < 1e6  # Concorde, planète active (la dernière de la liste a 7,3 M)

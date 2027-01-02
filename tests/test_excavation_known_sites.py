"""GRAZI-540 — Réutilisation des sites de fouille quand la carte reste incomplète."""

import pytest

from app import excavator, explorer
from .test_excavator import CONCORDE, EGIDE, STRATE, _bot, _forbidden, _launched, _run, _scan, _set

NEAR, FAR = "M58 80 21", "M68 75 95"


def _incomplete_map(game, monkeypatch: pytest.MonkeyPatch) -> None:
    """Les sites arrivent après la première page et ne figurent plus à l'écran après le dézoom."""
    game.set_exp(map_page_size=1, map_list_dead=True)
    monkeypatch.setattr(explorer, "LIST_PAGE_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(excavator, "FREE_ROWS_JS", "() => []")


def _active(site: str) -> dict:
    return {"origin": CONCORDE, "site": site, "hours": 3, "end_in": 3000}


def test_finished_site_can_be_used_again_without_sending_twice(game_client, game, monkeypatch) -> None:
    _scan(game_client)
    _set(game_client, mira="", sync=False, planets=[{"name": EGIDE, "copies": 1}])
    _run(game_client)
    assert [a["target"] for a in _launched(game)] == [NEAR]
    saved = _bot(game_client).excavations.daily()
    game.set_exc(active=[])
    _incomplete_map(game, monkeypatch)
    _set(game_client, mira="", sync=False, planets=[{"name": EGIDE, "copies": 3}])
    _run(game_client)
    assert [a["target"] for a in _launched(game)] == [NEAR, NEAR, FAR]
    assert _bot(game_client).excavations.daily() == saved
    assert any("site mémorisé" in row["msg"] and NEAR in row["msg"] for row in _bot(game_client).logs(100))
    assert not _forbidden(game)


def test_known_sites_exclude_missions_from_other_planets(game_client, game, monkeypatch) -> None:
    _scan(game_client)
    _set(game_client, mira="", sync=False)
    game_client.post("/api/excavations/scan").raise_for_status()
    game.set_exc(active=[_active(NEAR)])
    _incomplete_map(game, monkeypatch)
    _run(game_client)
    assert [a["target"] for a in _launched(game)] == [FAR]
    assert [t["site"] for t in _bot(game_client).excavations.tracked()] == [FAR]


@pytest.mark.parametrize("site", [NEAR, "illisible"])
def test_new_or_unreadable_mission_blocks_reuse_before_click(game_client, game, monkeypatch, site: str) -> None:
    _scan(game_client)
    _set(game_client, mira="", planets=[{"name": EGIDE, "copies": 1}])
    game_client.post("/api/excavations/scan").raise_for_status()
    _incomplete_map(game, monkeypatch)
    bot = _bot(game_client)
    find = bot.excavator._find_sites

    async def manual_launch(planet: str) -> list[dict]:
        game.set_exc(active=[_active(site)])
        return await find(planet)

    monkeypatch.setattr(bot.excavator, "_find_sites", manual_launch)
    _run(game_client)
    assert not _launched(game) and not bot.excavations.tracked()
    assert any("déjà en cours" in row["msg"] or "adresses des fouilles" in row["msg"] for row in bot.logs(100))


def test_no_reuse_when_a_complete_map_reports_no_sites(game_client, game) -> None:
    _scan(game_client)
    _set(game_client, mira="", planets=[{"name": STRATE, "copies": 1}])
    _bot(game_client).excavations.set_daily({STRATE: [{"address": NEAR}]}, 6, "test")
    _run(game_client)
    assert not _launched(game)
    assert not _bot(game_client).excavations.daily()["sites"][STRATE]


def test_incomplete_refresh_keeps_the_nearest_site_for_mira(game_client, game, monkeypatch) -> None:
    _scan(game_client)
    _set(game_client)
    store = _bot(game_client).excavations
    store.set_mira_cut(0.1)
    game_client.post("/api/excavations/scan").raise_for_status()
    _incomplete_map(game, monkeypatch)
    daily = game_client.post("/api/excavations/scan").json()["daily"]
    assert "derniers sites connus conservés" in daily["error"]
    assert [s["address"] for s in daily["sites"][EGIDE]] == [NEAR, FAR]
    assert all(s["source"] == "mémoire" for s in daily["sites"][EGIDE])
    summary = _run(game_client)
    assert [(a["target"], a["mira"]) for a in _launched(game)] == [(FAR, False)]
    assert "avec Mira Venn) partira" in summary


def test_partial_list_prefers_fresh_sites_and_keeps_backups(game_client, monkeypatch) -> None:
    bot = _bot(game_client)
    slot = {"planet": EGIDE, "index": 0}
    bot.excavations.set_daily({EGIDE: [{"address": NEAR}, {"address": FAR}]}, 6, "test")

    async def partial(planet: str) -> list[dict]:
        bot.excavator.map_view = {"incomplete": True}
        return [{"address": FAR, "source": "carte"}]

    async def remember(planet: str) -> None:
        pass

    monkeypatch.setattr(bot.excavator, "_find_sites", partial)
    monkeypatch.setattr(bot.excavator, "_remember", remember)
    scan = game_client.portal.call(bot.excavator._sites_of, [EGIDE])
    assert scan[0][EGIDE] == [{"address": FAR, "source": "carte"}, {"address": NEAR, "source": "mémoire"}]
    choose = bot.excavator._free_site
    assert game_client.portal.call(choose, slot, set()) == FAR
    assert game_client.portal.call(choose, slot, {FAR}) == NEAR
    assert game_client.portal.call(choose, slot, {NEAR, FAR}) is None
    assert bot.excavations.daily()["sites"][EGIDE] == scan[0][EGIDE]


def test_reuse_is_limited_to_valid_sites_from_the_same_planet(game_client) -> None:
    store = _bot(game_client).excavations
    store.set_daily({EGIDE: [{"address": NEAR}, {"address": NEAR}, {"address": "illisible"}, {}],
                     CONCORDE: [{"address": FAR}]}, 6, "test")
    assert store.candidate_sites(EGIDE, [], incomplete=True) == [{"address": NEAR, "source": "mémoire"}]
    assert store.candidate_sites(STRATE, [], incomplete=True) == []
    assert store.candidate_sites(EGIDE, [], incomplete=False) == []

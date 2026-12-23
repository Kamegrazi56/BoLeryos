"""Forages : réglages, suivi des trois phases (aller, extraction, retour), choix de la planète minière, API."""

import pytest

from app.miner import pick_site, sync_minings
from app.minings import MiningError, MiningStore, validate

EGIDE = "6-79-Egide"
SETTINGS = {"planets": [EGIDE], "resources": ["fer"], "miners": 200000, "slots": 2, "delay_min": 0, "delay_max": 0}


def test_valid_settings_and_defaults():
    assert validate(SETTINGS) == {**SETTINGS, "drills": ["foreuse"]}  # anciens réglages sans engin : la Foreuse, comme avant
    assert validate({})["planets"] == [] and validate({})["miners"] == 200000 and validate({})["drills"] == ["foreuse"]


def test_drills_choice_navette_foreuse_or_both():
    assert validate({**SETTINGS, "drills": ["navette"]})["drills"] == ["navette"]
    assert validate({**SETTINGS, "drills": ["navette", "foreuse"]})["drills"] == ["foreuse", "navette"]  # Foreuse d'abord
    navette_only = validate({**SETTINGS, "drills": ["navette"], "miners": 0})  # sans Foreuse, les Mineurs ne servent pas
    assert navette_only["miners"] == 200000


@pytest.mark.parametrize(
    "patch,message",
    [({"resources": []}, "ressource"), ({"planets": []}, "planète de départ"), ({"resources": ["or"]}, "Ressources"),
     ({"miners": 0}, "Mineurs"), ({"miners": 200001}, "Mineurs"), ({"slots": 0}, "Places"), ({"delay_min": None}, "Délai"),
     ({"delay_min": 30, "delay_max": 5}, "dépasse"), ({"drills": []}, "Engins"), ({"drills": ["station"]}, "Engins"),
     ({"drills": ["foreuse", "navette"], "miners": 0}, "Mineurs")],
)
def test_invalid_settings_are_refused(patch, message):
    with pytest.raises(MiningError, match=message):
        validate({**SETTINGS, **patch})


def test_settings_and_tracked_are_saved(tmp_path):
    store = MiningStore(str(tmp_path))
    store.replace(SETTINGS)
    store.set_tracked([{"planet": EGIDE, "site": "M68 18 22", "resource": "fer", "phase": "aller", "end": None, "ready": None, "delay": 0}])
    again = MiningStore(str(tmp_path))
    assert again.get() == {**SETTINGS, "drills": ["foreuse"]} and again.tracked()[0]["site"] == "M68 18 22"


def _card(kind, origin, destination, left=None, extracting=False):
    return {"kind": kind, "origin": origin, "destination": destination, "left": left, "extracting": extracting}


GOING = _card("Forage", {"name": EGIDE, "address": "M69 38 06"}, {"name": "Planete miniere", "address": "M68 18 22"}, left=600)
DIGGING = {**GOING, "left": None, "extracting": True}
BACK = _card("Retour", {"name": "Inconnue", "address": "M68 18 22"}, {"name": EGIDE, "address": "M69 38 06"}, left=300)
TRACKED = {"planet": EGIDE, "site": "M68 18 22", "resource": "fer", "phase": "aller", "end": None, "ready": None, "delay": 120.0}


def test_the_three_phases_of_a_forage():
    out, done = sync_minings([TRACKED], [GOING], SETTINGS, now=1000.0)
    assert out[0]["phase"] == "aller" and out[0]["ready"] is None and done == []
    out, _ = sync_minings(out, [DIGGING], SETTINGS, now=2000.0)
    assert out[0]["phase"] == "extraction" and out[0]["end"] is None  # fin inconnue : soute pleine ou planète épuisée
    out, _ = sync_minings(out, [BACK], SETTINGS, now=3000.0)
    assert (out[0]["phase"], out[0]["end"], out[0]["ready"]) == ("retour", 3300.0, 3420.0)
    out, done = sync_minings(out, [], SETTINGS, now=3350.0)  # rentrée : place libre après le délai
    assert out[0]["phase"] == "terminé" and out[0]["ready"] == 3420.0
    out, done = sync_minings(out, [], SETTINGS, now=3500.0)
    assert out == [] and done[0]["site"] == "M68 18 22"


def test_a_forage_launched_by_hand_is_adopted_but_not_an_other_fleet_return():
    other_return = _card("Retour", {"name": "Inconnue", "address": "M79 50 37"}, {"name": EGIDE, "address": "M69 38 06"}, left=100)
    out, _ = sync_minings([], [DIGGING, other_return], SETTINGS, now=0.0)
    assert [(t["site"], t["phase"]) for t in out] == [("M68 18 22", "extraction")]


OBJECTS = [
    {"kind": "PLANET", "address": "M69 38 06", "positionMilli": [11570000, 1544000]},
    {"kind": "MINING", "address": "M68 18 22", "miningResourceType": "fer", "positionMilli": [11500000, 1600000]},
    {"kind": "MINING", "address": "M78 16 44", "miningResourceType": "fer", "positionMilli": [11650000, 1650000]},
    {"kind": "MINING", "address": "M70 00 01", "miningResourceType": "cristal", "positionMilli": [11600000, 1500000]},
]


def test_the_nearest_mining_planet_of_a_chosen_resource_without_forage():
    assert pick_site(OBJECTS, "M69 38 06", None, ["fer"], set(), []) == {"address": "M68 18 22", "resource": "fer"}
    assert pick_site(OBJECTS, "M69 38 06", None, ["fer", "cristal"], set(), [])["address"] == "M70 00 01"
    assert pick_site(OBJECTS, "M69 38 06", None, ["fer"], {"M68 18 22"}, [])["address"] == "M78 16 44"  # déjà forée
    assert pick_site(OBJECTS, "M69 38 06", None, ["fer"], set(), ["M78 16 44"])["address"] == "M78 16 44"  # celle d'avant
    assert pick_site(OBJECTS, "M69 38 06", None, ["ether"], set(), []) is None


def test_the_api_saves_and_refuses(client):
    assert client.get("/api/minings").json()["resources"] == {"fer": "Fer", "cristal": "Cristal", "ether": "Éther"}
    assert client.get("/api/minings").json()["drills"] == {"foreuse": "Foreuse orbitale", "navette": "Navette de forage"}
    saved = client.put("/api/minings", json={**SETTINGS, "drills": ["navette"]})
    assert saved.status_code == 200 and saved.json()["settings"]["drills"] == ["navette"]
    assert client.put("/api/minings", json={**SETTINGS, "planets": []}).status_code == 422
    assert client.put("/api/minings", json=SETTINGS, headers={"Origin": "https://ailleurs.example"}).status_code == 403


def test_zone_survives_restart_and_resets_on_new_search(tmp_path):
    store = MiningStore(str(tmp_path))
    settings = store.replace(SETTINGS)
    store.record_zone(settings, EGIDE, 0, partial=True, retry=False)
    again = MiningStore(str(tmp_path))
    assert again.zone == 1 and again.pending_zones == [(EGIDE, 0)]
    again.replace({**settings, "slots": 1})
    assert again.zone == 1
    again.replace({**settings, "resources": ["ether"]})
    again.record_zone(settings, EGIDE, 0, partial=True, retry=False)
    refreshed = MiningStore(str(tmp_path))
    assert refreshed.zone == 0 and not refreshed.pending_zones


def test_neighbor_spiral_has_no_duplicates():
    from app.mining_search import offset

    positions = [offset(i) for i in range(80)]
    assert set(positions) == {(x, y) for x in range(-4, 5) for y in range(-4, 5)} - {(0, 0)}
    assert all(abs(x - a) + abs(y - b) == 1 for (x, y), (a, b) in zip(positions, positions[1:]))


def test_partial_or_stale_camera_move_does_not_count_as_a_zone():
    from app.mining_search import reached

    origin = {"mode": "DETAIL", "boundsMilli": [[-500, -500], [500, 500]]}
    east = {"mode": "DETAIL", "boundsMilli": [[300, -500], [1300, 500]]}
    assert reached(origin, east, 1, 0)
    assert not reached(origin, origin, 1, 0)
    assert not reached(origin, east, 2, 0)
    assert not reached(origin, {**east, "mode": "SUMMARY"}, 1, 0)


def test_already_centered_summary_without_response_zooms_in():
    import asyncio
    from unittest.mock import AsyncMock, call

    from app.mining_search import MiningSearch

    miner = AsyncMock()
    detail = {"mode": "DETAIL", "boundsMilli": [[0, 0], [100, 100]]}
    miner._next_window.side_effect = [None, detail]
    search = MiningSearch(miner, SETTINGS, set(), [])
    assert asyncio.run(search._detail([])) == detail
    assert miner._click_named.await_args_list == [call("Recentrer la carte"), call("Zoomer")]

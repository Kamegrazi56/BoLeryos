"""Regroupement des Errants par planète : adresses, calibrage de la place des secteurs, distances et groupes."""

import math

import pytest

from app.errant_calibration import anchors
from app.errant_geo import Geometry, estimate_scale, fit, group_by_planet, samples_from_objects, units

SCALE = (5.2, -4.4)  # le signe négatif de Y est volontaire : le calibrage doit le retrouver
ORIGINS = {"M": (1000.0, 200.0), "B": (-9000.0, 3000.0), "A": (-4000.0, -6000.0)}


def _true(address: str) -> tuple[str, float, float]:
    letter, x, y = units(address)
    return address, ORIGINS[letter][0] + SCALE[0] * x, ORIGINS[letter][1] + SCALE[1] * y


def _samples(*addresses: str) -> list[tuple[str, float, float]]:
    return [_true(a) for a in addresses]


MEASURES = _samples("M69 34 68", "M69 37 24", "M97 50 19", "B05 10 20", "B07 80 40", "B12 33 90", "A05 12 22", "A03 70 10")


def test_an_address_gives_its_sector_and_its_steps():
    assert units("I27 62 39") == ("I", 762, 239)
    assert units("M69 38 06") == ("M", 938, 606)
    assert units("127 62 39") is None and units("") is None and units(None) is None


def test_the_scale_is_found_with_its_sign_from_real_positions():
    sx, sy = estimate_scale(MEASURES)
    assert (round(sx, 3), round(sy, 3)) == SCALE


def test_the_scale_is_undetermined_with_one_measure_per_sector_or_absurd_values():
    assert estimate_scale(_samples("M69 34 68", "B05 10 20")) is None
    absurd = [("M69 34 68", 0.0, 0.0), ("M69 37 24", 1000.0, 1000.0), ("M97 50 19", 5000.0, 5000.0)]
    assert estimate_scale(absurd) is None


def test_the_fit_places_every_sector_and_predicts_positions():
    geo = fit(MEASURES)
    assert geo is not None and geo.residual < 0.2 and set(geo.origins) == {"M", "A", "B"}
    for address in ("M10 10 10", "B33 33 33", "A99 99 99"):
        expected = _true(address)
        got = geo.position(address)
        assert math.hypot(got[0] - expected[1], got[1] - expected[2]) < 0.5
    assert geo.position("Z01 01 01") is None  # secteur jamais mesuré


def test_a_fit_with_contradicting_measures_is_refused():
    bad = MEASURES + [("M69 34 68", 90_000.0, -90_000.0), ("M69 37 24", -90_000.0, 90_000.0)]
    assert fit([m for m in bad if m[0][0] == "M"] + _samples("B05 10 20", "B07 80 40", "B12 33 90")) is None


def test_the_known_scale_and_sectors_are_kept_when_the_new_measures_cannot_give_them():
    known = fit(MEASURES)
    one_each = _samples("M69 34 68", "B05 10 20")  # pas assez pour l'échelle
    again = fit(one_each, known=known)
    assert again is not None and again.scale == known.scale and set(again.origins) == {"M", "A", "B"}
    assert fit(one_each) is None


def test_the_geometry_survives_a_round_trip_and_ignores_garbage():
    geo = fit(MEASURES)
    assert Geometry.from_dict(geo.to_dict()).position("M10 10 10") == pytest.approx(geo.position("M10 10 10"))
    assert Geometry.from_dict(None) is None and Geometry.from_dict({"scale": [1], "origins": {}}) is None


def test_window_objects_give_measures_and_the_centre_replaces_a_hidden_target():
    objects = [{"kind": "PVE_PLANET", "address": "M69 34 68", "positionMilli": [7000, 8000]},
               {"kind": "FREE_SLOT", "address": "pas une adresse", "positionMilli": [1, 2]}, {"kind": "X"}, "bruit"]
    assert samples_from_objects(objects) == [("M69 34 68", 7.0, 8.0)]
    bounds = [[0, 0], [2000, 4000]]
    assert samples_from_objects(objects, ("M69 40 10", bounds)) == [("M69 34 68", 7.0, 8.0), ("M69 40 10", 1.0, 2.0)]
    assert samples_from_objects(objects, ("M69 34 68", bounds)) == [("M69 34 68", 7.0, 8.0)]  # déjà dans la fenêtre


def test_one_anchor_per_sector_with_the_players_planets_first():
    errants = {"K": {"planets": [{"address": "B05 10 20"}, {"address": "M69 34 68"}]}, "L": {"planets": [{"address": "A05 10 20"}]}}
    mine = [{"name": "Colonie 1", "coords": "M69 40 10"}, {"name": "Cassée", "coords": "?"}]
    assert anchors(errants, mine) == {"M": "M69 40 10", "B": "B05 10 20", "A": "A05 10 20"}


def _entry(name, rank, *places, points=1000):
    return {"name": name, "rank": rank, "faction": "noctes", "points": points,
            "planets": [{"planet": f"{name} {i}", "address": a} for i, a in enumerate(places, start=1)]}


def test_each_errant_planet_goes_under_the_nearest_planet_of_the_player():
    geo = fit(MEASURES)
    mine = [{"name": "Colonie 1", "coords": "M69 40 10"}, {"name": "Colonie 2", "coords": "A05 12 22"}]
    errants = [_entry("Kairo", 1, "B05 10 20", "M69 34 68"), _entry("Lyra", 2, "A05 10 20"), _entry("Torek", 3, "M97 50 19")]
    out = group_by_planet(errants, mine, geo)
    by_planet = {g["planet"]: [(e["name"], e["address"]) for e in g["entries"]] for g in out["planets"]}
    assert by_planet == {"Colonie 1": [("Kairo", "M69 34 68"), ("Torek", "M97 50 19")],
                         "Colonie 2": [("Kairo", "B05 10 20"), ("Lyra", "A05 10 20")]}  # Kairo sous chacune de ses deux planètes
    assert out["unknown"] == [] and out["calibrated"] is True
    lyra = out["planets"][1]["entries"][1]
    assert lyra["distance"] < 20 and lyra["rank"] == 2


def test_planets_with_no_known_position_are_listed_apart():
    geo = fit(MEASURES)
    mine = [{"name": "Colonie 1", "coords": "M69 40 10"}]
    out = group_by_planet([_entry("Ghost", 1, "Z01 01 01")], mine, geo)
    assert out["planets"][0]["entries"] == [] and [e["name"] for e in out["unknown"]] == ["Ghost"]
    none = group_by_planet([_entry("Ghost", 1, "M01 01 01")], mine, None)
    assert none["calibrated"] is False and none["residual"] is None and len(none["unknown"]) == 1

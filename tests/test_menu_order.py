"""Ordre des onglets du menu des Réglages, enregistré avec les préférences (GRAZI-177)."""

from pathlib import Path

import pytest

from app.preferences import Preferences, PreferencesError, validate

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def test_default_order_is_empty():
    assert validate({})["menu_order"] == []


def test_order_is_saved_and_reloaded(tmp_path):
    prefs = Preferences(str(tmp_path))
    prefs.update({"menu_order": ["slots", "errants", "spying"]})
    assert Preferences(str(tmp_path)).get()["menu_order"] == ["slots", "errants", "spying"]


def test_other_updates_keep_the_order(tmp_path):
    prefs = Preferences(str(tmp_path))
    prefs.update({"menu_order": ["slots"]})
    prefs.update({"engine": "browser"})
    assert prefs.get()["menu_order"] == ["slots"]


def test_empty_list_restores_the_original_order(tmp_path):
    prefs = Preferences(str(tmp_path))
    prefs.update({"menu_order": ["slots"]})
    prefs.update({"menu_order": []})
    assert prefs.get()["menu_order"] == []


@pytest.mark.parametrize("bad", ["slots", ["slots", "slots"], [1], ["<script>"], ["a"] * 41, [""], None])
def test_invalid_order_is_refused(bad, tmp_path):
    with pytest.raises(PreferencesError):
        Preferences(str(tmp_path)).update({"menu_order": bad})


def test_api_accepts_and_returns_the_order(game_client):
    res = game_client.put("/api/preferences", json={"menu_order": ["errants", "slots"]})
    assert res.status_code == 200
    assert game_client.get("/api/preferences").json()["preferences"]["menu_order"] == ["errants", "slots"]
    assert game_client.put("/api/preferences", json={"menu_order": ["x y"]}).status_code == 422


def test_ruins_and_foundry_have_their_own_event_section():
    html = (STATIC / "reglages.html").read_text(encoding="utf8")
    menu = html[html.index('class="tabs side-nav"'):html.index('id="save-msg"')]
    titles = [t for t in ("Bot", "Économie", "Opérations", "Événement", "Alliance") if f">{t}</p>" in menu]
    assert titles == ["Bot", "Économie", "Opérations", "Événement", "Alliance"]
    event = menu[menu.index(">Événement</p>"):menu.index(">Alliance</p>")]
    assert 'id="tab-ruins"' in event and 'id="tab-foundry"' in event and event.count('role="tab"') == 2
    assert 'id="tab-ruins"' not in menu[:menu.index(">Événement</p>")]

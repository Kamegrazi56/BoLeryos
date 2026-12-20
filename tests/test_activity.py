"""État d'activité affiché à côté du bouton ON/OFF : passage en cours, attente d'un minuteur, bloqué, arrêté."""

import asyncio
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from app.features import Feature
from app.main import create_app

from .test_features import build, enable, make, manual


def test_bot_off_reports_off():
    sched, _, _, _ = make()
    enable(sched, "a")
    assert sched.activity() == {"state": "off"}
    assert sched.summary()["activity"]["state"] == "off"


def test_bot_on_without_any_enabled_feature_is_idle_with_nothing_planned():
    async def scenario():
        sched, _, _, _ = make()
        manual(sched)
        assert sched.activity() == {"state": "idle", "next": None}

    asyncio.run(scenario())


def test_idle_reports_the_nearest_feature_timer():
    async def scenario():
        sched, _, clock, _ = make()
        enable(sched, "a", 10, 10)  # 10 min
        enable(sched, "b", 1, 1)  # 1 min
        manual(sched)
        for _ in range(2):
            await sched.step()  # les deux passages ont lieu tout de suite, puis chacun a son minuteur
        clock.now += 5
        act = sched.activity()
        assert act["state"] == "idle"
        assert act["next"]["id"] == "b" and act["next"]["label"] == "B"
        assert 50 < act["next"]["in_s"] <= 60

    asyncio.run(scenario())


def test_idle_next_feature_is_the_one_due_first_not_the_first_in_the_list():
    async def scenario():
        sched, _, _, _ = make()
        enable(sched, "a", 30, 30)
        enable(sched, "c", 2, 2)
        manual(sched)
        await sched.step()
        await sched.step()
        assert sched.activity()["next"]["id"] == "c"

    asyncio.run(scenario())


def test_a_running_pass_is_reported_with_its_feature():
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(bot):
            started.set()
            await release.wait()
            return "fini"

        sched, _, _ = build((Feature("a", "Exploration", "", slow),))
        sched.update("a", {"enabled": True, "min_minutes": 1, "max_minutes": 1})
        sched.start()
        await started.wait()
        start = sched.started_at
        assert start is not None and start > 0
        assert sched.activity() == {"state": "running", "feature": {"id": "a", "label": "Exploration"}}
        sched.stop()
        assert sched.started_at == start
        assert sched.activity() == {"state": "stopping", "feature": {"id": "a", "label": "Exploration"}}
        release.set()
        await sched._task
        assert sched.started_at is None
        assert sched.activity() == {"state": "off"}

    asyncio.run(scenario())


def test_a_due_pass_that_cannot_start_is_reported_as_blocked_with_the_reason():
    async def scenario():
        sched, _, _, runs = make(blocker=lambda: "le bot n'est pas dans une partie")
        enable(sched, "a")
        manual(sched)
        await sched.step()
        assert runs == []
        assert sched.activity() == {"state": "blocked", "reason": "le bot n'est pas dans une partie"}

    asyncio.run(scenario())


def test_a_due_feature_outside_its_own_hours_shows_its_pause_in_the_next_entry():
    async def scenario():
        sched, bot, clock, _ = make()
        bot.feature_pause = lambda fid: "hors horaires (reprise à 08:00)" if fid == "a" else None
        enable(sched, "a", 1, 1)
        manual(sched)
        clock.now += 1000
        act = sched.activity()
        assert act["state"] == "idle"
        assert act["next"]["id"] == "a" and act["next"]["paused"].startswith("hors horaires")
        assert act["next"]["in_s"] == 0

    asyncio.run(scenario())


@pytest.fixture
def api(settings, tmp_path, monkeypatch):
    """Client sur une instance « principale » reprise d'un ancien /data ; Chromium n'est pas lancé."""
    from app.instance_manager import InstanceManager

    monkeypatch.setattr(InstanceManager, "_kick", staticmethod(lambda bot: None))
    (tmp_path / "preferences.json").write_text("{}", encoding="utf8")  # une instance existe (sinon l'API répond 409)
    with TestClient(create_app(replace(settings, data_dir=str(tmp_path)))) as c:
        yield c


def test_status_api_exposes_the_activity_next_to_the_bot_switch(api):
    assert api.get("/api/status").json()["scheduler"]["activity"] == {"state": "off"}
    assert api.put("/api/features/test", json={"enabled": True, "min_minutes": 0.01, "max_minutes": 0.01}).status_code == 200
    assert api.post("/api/bot/start").json()["bot_on"] is True
    deadline = time.time() + 5
    act = api.get("/api/status").json()["scheduler"]["activity"]
    while time.time() < deadline and act["state"] not in ("blocked", "running"):
        time.sleep(0.1)
        act = api.get("/api/status").json()["scheduler"]["activity"]
    assert act["state"] == "blocked" and "partie" in act["reason"]  # le bot n'est pas dans une partie : passage dû mais bloqué
    assert api.get("/api/features").json()["activity"]["state"] == "blocked"
    assert api.post("/api/bot/stop").json()["bot_on"] is False
    assert api.get("/api/status").json()["scheduler"]["activity"] == {"state": "off"}


def test_next_is_the_feature_that_really_runs_first_not_one_blocked_until_tomorrow():
    """GRAZI-138 : le Piratage dû mais hors horaires jusqu'à demain ne masque pas une fonction qui passe dans 10 min."""
    async def scenario():
        sched, bot, clock, _ = make()
        bot.feature_pause = lambda fid: "hors horaires — reprise demain à 09:00" if fid == "a" else None
        bot.feature_resume_in = lambda fid: 20 * 3600.0 if fid == "a" else 0.0
        enable(sched, "a", 1, 1)
        enable(sched, "b", 10, 10)
        manual(sched)
        await sched.step()  # b passe tout de suite, puis son minuteur repart (10 min)
        clock.now += 1000  # a est dû depuis longtemps, mais bloqué jusqu'à demain
        act = sched.activity()
        assert act["next"]["id"] == "b" and "paused" not in act["next"]

    asyncio.run(scenario())


def test_next_shows_the_blocked_feature_when_its_plage_starts_before_the_others():
    async def scenario():
        sched, bot, clock, _ = make()
        bot.feature_pause = lambda fid: "hors horaires — reprise à 08:00" if fid == "a" else None
        bot.feature_resume_in = lambda fid: 600.0 if fid == "a" else 0.0
        enable(sched, "a", 1, 1)
        enable(sched, "b", 120, 120)
        manual(sched)
        await sched.step()
        clock.now += 1000
        act = sched.activity()
        assert act["next"]["id"] == "a" and act["next"]["paused"].startswith("hors horaires") and act["next"]["in_s"] == 600

    asyncio.run(scenario())


def test_next_without_any_plage_planned_stays_listed_last():
    async def scenario():
        sched, bot, clock, _ = make()
        bot.feature_pause = lambda fid: "hors horaires — aucune plage prévue" if fid == "a" else None
        bot.feature_resume_in = lambda fid: None if fid == "a" else 0.0
        enable(sched, "a", 1, 1)
        manual(sched)
        clock.now += 1000
        act = sched.activity()
        assert act["next"]["id"] == "a" and act["next"]["in_s"] is None and act["next"]["paused"]

    asyncio.run(scenario())

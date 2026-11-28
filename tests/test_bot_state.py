"""GRAZI-74 : au redémarrage, chaque instance reprend l'état ON/OFF de son dernier ordre."""

import asyncio
from dataclasses import replace

from app.account import Account
from app.bot_state import BotState
from app.browser_host import BrowserHost
from app.features import Feature, FeatureStore
from app.instance_manager import InstanceManager
from app.pause import BotPause
from app.scheduler import Scheduler

from .test_features import Clock, FakeBot
from .test_instance_manager import _manager, no_browser  # noqa: F401  (fixture)


def _scheduler(tmp_path) -> Scheduler:
    features = (Feature("a", "A", "test", lambda bot: None),)
    store = FeatureStore(str(tmp_path), features, floor=0.5)
    return Scheduler(FakeBot(), store, features, blocker=lambda: None, gap=(0, 0), tick=0.01, clock=Clock(),
                     state=BotState(str(tmp_path)))


def test_the_last_order_is_restored_by_a_new_scheduler(tmp_path):
    async def scenario():
        first = _scheduler(tmp_path)
        first.start()
        await first.shutdown()  # arrêt de l'application : n'écrit rien
        again = _scheduler(tmp_path)
        assert again.restore() and again.on
        again.stop()
        await again.shutdown()
        third = _scheduler(tmp_path)
        assert not third.restore() and not third.on

    asyncio.run(scenario())


def test_without_a_saved_state_the_bot_stays_off(tmp_path):
    sched = _scheduler(tmp_path)
    assert not sched.restore() and not sched.on
    (tmp_path / "bot_state.json").write_text("pas du json", encoding="utf8")
    assert not _scheduler(tmp_path).restore()


def test_a_pause_in_progress_counts_as_off_after_a_restart(tmp_path):
    async def scenario():
        sched = _scheduler(tmp_path)
        gate = asyncio.Event()

        async def fake_sleep(seconds):
            await gate.wait()

        sched.pause = BotPause(sched, fake_sleep)
        sched.start()
        sched.pause.start(30)
        await sched.shutdown()
        assert not _scheduler(tmp_path).restore()

    asyncio.run(scenario())


def test_the_end_of_a_pause_saves_on_again(tmp_path):
    async def scenario():
        sched = _scheduler(tmp_path)

        async def fake_sleep(seconds):
            return

        sched.pause = BotPause(sched, fake_sleep)
        sched.start()
        sched.pause.start(30)
        for _ in range(100):
            if sched.on:
                break
            await asyncio.sleep(0.01)
        await sched.shutdown()
        assert BotState(str(tmp_path)).was_on()

    asyncio.run(scenario())


def test_each_instance_restarts_in_its_own_state(settings, tmp_path, no_browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.instance_manager.STARTUP_STAGGER_SECONDS", 0.0)

    async def first_run():
        manager = _manager(settings, tmp_path)
        orion = manager.create("Orion")["id"]
        await manager.start(orion)
        manager.resolve(manager.default_id).scheduler.start()  # principale : ON ; Orion : reste OFF
        await manager.shutdown()
        return manager.default_id, orion

    async def second_run():
        manager = _manager(settings, tmp_path, autostart=True)
        await manager.startup()
        await manager._startup_task
        states = {iid: manager.resolve(iid).scheduler.on for iid in (main, orion)}
        await manager.shutdown()
        return states

    main, orion = asyncio.run(first_run())
    assert asyncio.run(second_run()) == {main: True, orion: False}


def test_a_stopped_instance_does_not_come_back_on(settings, tmp_path, no_browser, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.instance_manager.STARTUP_STAGGER_SECONDS", 0.0)

    async def scenario():
        manager = _manager(settings, tmp_path)
        orion = manager.create("Orion")["id"]
        await manager.start(orion)
        manager.resolve(orion).scheduler.start()
        await manager.stop(orion)
        await manager.start(orion)
        assert not manager.resolve(orion).scheduler.on
        await manager.shutdown()
        return orion

    orion = asyncio.run(scenario())
    assert not BotState(str(tmp_path / "instances" / orion)).was_on()

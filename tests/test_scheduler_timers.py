"""Minuteur du jeu avec contrôle du joueur (Constructions, Recherches, Explorations) : l'heure annoncée par la fonctionnalité
décide du prochain passage ; le minuteur min/max du joueur reste le contrôle quand elle attend quelque chose d'inconnu."""

import asyncio
import time

from app.features import Feature
from tests.test_features import build, manual

TIMER = {"enabled": True, "min_minutes": 25, "max_minutes": 60}  # minuteur du joueur : 42,5 min au milieu (rng fixe)


def _scenario(due, loop):
    async def run(bot):
        return "fait"

    feature = Feature("f", "F", "test", run, next_due=lambda bot: due["at"], needs_loop=lambda bot: loop["on"])
    sched, _bot, clock = build((feature,))
    sched.update("f", TIMER)

    async def next_delay():
        clock.now = sched._runtime["f"].next_at
        assert await sched.step() is True
        return sched._runtime["f"].next_at - clock.now

    return sched, next_delay


def test_with_known_times_the_scheduler_returns_at_the_announced_time_plus_a_small_delay():
    due, loop = {"at": None}, {"on": False}
    sched, next_delay = _scenario(due, loop)

    async def scenario():
        manual(sched)
        due["at"] = time.time() + 600  # une fin de file dans 10 min
        assert 625 <= await next_delay() <= 635  # + 15 à 45 s au hasard (milieu : 30 s)
        due["at"] = time.time() + 5 * 3600  # dans 5 h : vérification de secours au bout de 2 h
        assert await next_delay() == 7200

    asyncio.run(scenario())


def test_the_players_timer_stays_the_check_when_something_unknown_is_awaited():
    due, loop = {"at": None}, {"on": True}  # ex. une planète attend des ressources
    sched, next_delay = _scenario(due, loop)

    async def scenario():
        manual(sched)
        due["at"] = time.time() + 600
        assert 625 <= await next_delay() <= 635  # l'heure annoncée tombe avant le minuteur : elle passe devant
        due["at"] = time.time() + 5 * 3600
        assert await next_delay() == 2550  # sinon le minuteur du joueur (25 à 60 min) sert de contrôle

    asyncio.run(scenario())


def test_without_any_known_time_the_players_timer_applies():
    due, loop = {"at": None}, {"on": False}
    sched, next_delay = _scenario(due, loop)

    async def scenario():
        manual(sched)
        assert await next_delay() == 2550

    asyncio.run(scenario())


def test_an_unreadable_time_falls_back_on_the_players_timer():
    async def run(bot):
        return "fait"

    def broken(bot):
        raise RuntimeError("heure illisible")

    feature = Feature("f", "F", "test", run, next_due=broken, needs_loop=lambda bot: False)
    sched, _bot, clock = build((feature,))
    sched.update("f", TIMER)

    async def scenario():
        manual(sched)
        clock.now = sched._runtime["f"].next_at
        assert await sched.step() is True
        assert sched._runtime["f"].next_at - clock.now == 2550

    asyncio.run(scenario())

"""Conseils et relecture par instance. Seul l'ordonnanceur peut engager une dépense."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from playwright.async_api import Error as PlaywrightError
from pydantic import Field

from .numbers import norm
from .optimisation_control import CATALOG, Domain, Options, Order, PlanetDomain, PlanetName, Revision, Selection
from .optimisation_read import refresh
from .optimisation_snapshot import snapshot
from .planets import GameUiError, Interrupted
from .scan_cache import is_fresh

if TYPE_CHECKING:
    from .bot import BotSession


class Switch(Selection):
    # L'interrupteur global reprend les trois domaines. Les anciens clients peuvent en préciser un sous-ensemble.
    domains: list[Domain] = Field(default_factory=lambda: list(CATALOG), max_length=3)


class DomainSwitch(Revision):
    enabled: bool


class PlanetSwitch(DomainSwitch):
    planet: PlanetName


class AddOrder(Revision):
    order: Order


class RemoveOrder(Revision):
    planet: PlanetName


def _check_revision(bot, revision: int) -> None:
    if revision != bot.optimisation.policy.revision:
        raise HTTPException(409, "Le pilotage ou les priorités ont changé. Vérifiez vos choix avant de réessayer.")


def _save(bot, changes: dict, wake: list[str]) -> dict:
    control = bot.optimisation
    lab = changes.get("research_planet", control.policy.research_planet)
    if lab and "research_planet" in changes and sum(p["name"] == lab for p in bot.supervisor.scanned_planets) != 1:
        raise HTTPException(409, "Relisez le jeu pour vérifier la planète de recherche.")
    if lab and any(o.domain == "researches" and o.planet != lab for o in changes.get("orders", control.policy.orders)):
        raise HTTPException(409, "Un ordre de recherche vise une autre planète. Vérifiez la priorité et le laboratoire choisi.")
    previous = {fid for fid in CATALOG if control.active(fid)}
    try:
        if "domains" in changes:
            control.take_over(bot.scheduler.store, changes["domains"], **changes)
        else:
            control.save(**changes)
    except ValueError as exc:
        raise HTTPException(422, "Un seul ordre par planète et une seule recherche pour le compte.") from exc
    except OSError as exc:
        raise HTTPException(503, "Enregistrement impossible. Les réglages précédents sont conservés.") from exc
    for fid in CATALOG:
        if (fid in previous) != control.active(fid):
            bot.scheduler.change_pilot(fid)
    for domain in wake:
        bot.scheduler.wake(domain)
    return control.describe(bot)


def _check_order(bot, order: Order) -> None:
    if not bot.optimisation.active(order.domain, order.planet):
        raise HTTPException(409, "Activez d’abord le pilotage de cette fonction sur cette planète.")
    inventory = bot.inventory.get()
    current = order.current(inventory)
    if (inventory["error"] or not is_fresh(inventory["read_at"], 3600)
            or type(current) is not int or current < 0
            or sum(p["name"] == order.planet for p in bot.supervisor.scanned_planets) != 1):
        raise HTTPException(409, "Relisez le jeu pour vérifier la planète et le niveau ou l’effectif.")
    if order.target <= current:
        raise HTTPException(422, "La cible doit dépasser le niveau ou l’effectif actuel.")
    if order.domain != "populations" and order.target != current + 1:
        raise HTTPException(422, "Un ordre ponctuel porte sur le prochain niveau uniquement.")


def _read_blocker(bot: BotSession) -> str | None:
    if reason := bot.supervisor.game_blocker():
        return reason
    if bot.work.locked() or bot.optimisation.readings.progress:
        return "Le bot est occupé. Attendez la fin de la lecture ou du passage."
    return None


def _run_blocker(bot: BotSession) -> str | None:
    control = bot.optimisation
    if control.error:
        return "Réglages illisibles. Vérifiez le pilotage."
    active = [fid for fid in CATALOG if control.active(fid)]
    if not active:
        return "Activez au moins une fonction dans Optimisation."
    if not bot.scheduler.on:
        return "Le bot est arrêté ou en pause."
    for fid in active:
        if reason := bot.feature_pause(fid):
            return reason
        if bot.scheduler.pending(fid):
            return "Un passage d’Optimisation est déjà demandé."
    return None


async def _refresh(bot: BotSession) -> int:
    state = bot.optimisation.readings
    try:
        return await refresh(bot)
    except (Interrupted, GameUiError, PlaywrightError) as exc:
        state.error = f"Relecture interrompue. {state.progress} Derniers prix conservés."
        raise HTTPException(409, state.error) from exc
    finally:
        state.progress = ""


def _check_pass(bot: BotSession, revision: int) -> None:
    _check_revision(bot, revision)
    if reason := bot.supervisor.game_blocker() or _run_blocker(bot):
        raise HTTPException(409, reason)


def _install_actions(app: FastAPI, bot: BotSession, check_origin: Callable[[Request], None]) -> None:
    @app.get("/api/optimisation")
    async def api_optimisation() -> JSONResponse:
        blocked = _read_blocker(bot)
        return JSONResponse({**snapshot(bot), "control": bot.optimisation.describe(bot),
                             "read_blocked": blocked, "run_blocked": _run_blocker(bot) or blocked},
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/optimisation/refresh")
    async def read_game(request: Request) -> dict:
        check_origin(request)
        if reason := _read_blocker(bot):
            raise HTTPException(409, reason)
        async with bot.work:
            return {"planets": await _refresh(bot)}

    @app.post("/api/optimisation/run")
    async def run_now(body: Revision, request: Request) -> dict:
        check_origin(request)
        if reason := _read_blocker(bot):
            raise HTTPException(409, reason)
        async with bot.work:
            _check_pass(bot, body.revision)
            # Un clic juste après « Relire le jeu » ne doit pas refaire toute la tournée.
            readings = bot.optimisation.readings
            if readings.error or not is_fresh(readings.at, 300):
                await _refresh(bot)
            _check_pass(bot, body.revision)
            order = bot.optimisation.schedule(bot.scheduler.store.order)
            domains = [fid for fid in order if bot.optimisation.active(fid)]
            for fid in domains:
                bot.scheduler.wake(fid)
            return {"requested": domains}


def _install_switches(app: FastAPI, bot: BotSession, check_origin: Callable[[Request], None]) -> None:
    @app.put("/api/optimisation/settings")
    async def settings(body: Switch, request: Request):
        check_origin(request)
        _check_revision(bot, body.revision)
        changes = body.model_dump(exclude={"revision"}, exclude_unset=True)
        return _save(bot, {**changes, "domains": body.domains if body.enabled else [], "suspended": []}, [])

    @app.put("/api/optimisation/domains/{domain}")
    async def switch_domain(domain: Domain, body: DomainSwitch, request: Request) -> dict:
        check_origin(request)
        _check_revision(bot, body.revision)
        control = bot.optimisation
        if control.error:
            raise HTTPException(409, "Réglages illisibles. Vérifiez le pilotage avant de réessayer.")
        if control.active(domain) == body.enabled and domain not in control.policy.suspended:
            return control.describe(bot)
        return _save(bot, control.selection_for(domain, body.enabled), [])

    @app.put("/api/optimisation/planets/{domain}")
    async def switch_planet(domain: PlanetDomain, body: PlanetSwitch, request: Request) -> dict:
        check_origin(request)
        _check_revision(bot, body.revision)
        control = bot.optimisation
        if control.error or domain in control.policy.suspended:
            raise HTTPException(409, "Vérifiez le pilotage de cette fonction avant de la réactiver.")
        names = [p["name"] for p in bot.supervisor.scanned_planets]
        if body.planet not in names or len(set(map(norm, names))) != len(names):
            raise HTTPException(409, "Planète absente ou ambiguë. Relisez le jeu avant de réessayer.")
        if control.active(domain, body.planet) == body.enabled:
            return control.describe(bot)
        changes = control.select_planet(domain, body.planet, body.enabled, names)
        return _save(bot, changes, [domain] if body.enabled else [])


def install_optimisation(app: FastAPI, bot: BotSession, check_origin: Callable[[Request], None]) -> None:
    _install_actions(app, bot, check_origin)
    _install_switches(app, bot, check_origin)

    @app.patch("/api/optimisation/settings")
    async def options(body: Options, request: Request):
        """Adapter la fréquence ou le transport sans reprendre une liste ou une suspension."""
        check_origin(request)
        _check_revision(bot, body.revision)
        return _save(bot, body.model_dump(exclude={"revision"}, exclude_unset=True), [])

    @app.post("/api/optimisation/orders")
    async def add_order(body: AddOrder, request: Request):
        check_origin(request)
        _check_revision(bot, body.revision)
        _check_order(bot, body.order)
        orders = [*bot.optimisation.policy.orders, body.order]
        return _save(bot, {"orders": orders}, [body.order.domain])

    @app.post("/api/optimisation/orders/cancel")
    async def remove_order(body: RemoveOrder, request: Request):
        check_origin(request)
        _check_revision(bot, body.revision)
        old = bot.optimisation.policy.orders
        orders = [o for o in old if o.planet != body.planet]
        if len(orders) == len(old):
            raise HTTPException(404, "Cet ordre n’existe plus.")
        return _save(bot, {"orders": orders}, [o.domain for o in old if o.planet == body.planet])

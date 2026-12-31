"""Consultation des conseils et réglages par instance. Aucune action de jeu depuis HTTP."""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from .optimisation_control import CATALOG, Domain, Options, Order, Revision, Selection
from .optimisation_snapshot import snapshot
from .scan_cache import is_fresh


class Switch(Selection):
    # L'interrupteur global reprend les trois domaines. Les anciens clients peuvent en préciser un sous-ensemble.
    domains: list[Domain] = Field(default_factory=lambda: list(CATALOG), max_length=3)


class DomainSwitch(Revision):
    enabled: bool


class AddOrder(Revision):
    order: Order


class RemoveOrder(Revision):
    planet: str = Field(min_length=1, max_length=60)


def _check_revision(bot, revision: int) -> None:
    if revision != bot.optimisation.policy.revision:
        raise HTTPException(409, "Le pilotage ou les priorités ont changé. Vérifiez vos choix avant de réessayer.")


def _save(bot, changes: dict, wake: list[str]) -> dict:
    control = bot.optimisation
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
    if not bot.optimisation.active(order.domain):
        raise HTTPException(409, "Activez d’abord le pilotage de ce domaine.")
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


def install_optimisation(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    @app.get("/api/optimisation")
    async def api_optimisation():
        return JSONResponse({**snapshot(bot), "control": bot.optimisation.describe(bot)},
                            headers={"Cache-Control": "no-store"})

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

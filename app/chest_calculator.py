"""Possibilité de financer les trois ressources sur la planète active."""

import asyncio
from collections import Counter
from pathlib import Path
from typing import Annotated, Callable

import z3
from fastapi import FastAPI, HTTPException, Request
from playwright.async_api import Error as BrowserError
from pydantic import BaseModel, Field

Amount = Annotated[int, Field(strict=True, ge=0, le=2**53-1)]
Triple = tuple[Amount, Amount, Amount]
SCAN = Path(__file__).with_name("chest_scan.js").read_text(encoding="utf-8")


class Target(BaseModel):
    resources: Triple


class Item(BaseModel):
    type: str
    quantity: Amount


class Offer(BaseModel):
    hours: Amount
    cost: Annotated[Amount, Field(gt=0)]
    gains: Triple


class PlanningData(BaseModel):
    stocks: Triple
    capacities: Triple
    echoes: Amount
    offers: Annotated[list[Offer], Field(min_length=1)]


class Snapshot(PlanningData):
    planet: str
    inventory: list[Item]
    gains: dict[int, Triple]
    limits: dict[int, Amount]


def chest_groups(scan: Snapshot) -> list[dict]:
    owned: Counter[str] = Counter()
    for item in scan.inventory:
        owned[item.type] += item.quantity
    groups = []
    for hours, key in ((1, "resource_chest_1h"), (6, "resource_chest_6h"), (24, "resource_chest")):
        quantity = owned[key]
        usable = quantity if hours == 1 else min(quantity, scan.limits[hours])
        groups.append(dict(label=f"{hours} h", owned=quantity, usable=usable, gains=scan.gains[hours]))
    for i, key in enumerate(("iron_chest", "crystal_chest", "ether_chest")):
        gains = [0, 0, 0]
        gains[i] = scan.gains[6][i]
        label = ("Fer", "Cristal", "Éther")[i]
        groups.append(dict(label=label, owned=owned[key], usable=owned[key], gains=gains))
    return groups


def optimize(scan: "PlanningData", groups: list[dict], goal: Triple, budget: int | None) -> dict:
    ctx = z3.Context()
    solver = z3.Optimize(ctx=ctx)
    solver.set(timeout=8000)
    stock = list(scan.stocks)
    uses, buys, costs = [], [], []
    for index, group in enumerate(groups):
        row = [z3.Int(f"coffre_{index}_{i}", ctx) for i in range(3)]
        solver.add(sum(row) <= group["usable"])
        for i, gain in enumerate(group["gains"]):
            solver.add(row[i] >= 0 if gain else row[i] == 0)
            stock[i] += row[i] * gain
        uses.append(row)
    for index, offer in enumerate(scan.offers):
        row = [z3.Int(f"achat_{index}_{i}", ctx) for i in range(3)]
        for i, gain in enumerate(offer.gains):
            solver.add(row[i] >= 0 if gain else row[i] == 0)
            stock[i] += row[i] * gain
            costs.append(row[i] * offer.cost)
        buys.append(row)
    cost = sum(costs)
    if budget is not None:
        solver.add(cost <= budget)
    missing = [z3.If(value < need, need - value, 0) for value, need in zip(stock, goal)]
    objectives = [solver.minimize(expr) for expr in
                  (sum(missing), cost, sum(map(sum, uses)), sum(map(sum, buys)))]
    if solver.check() != z3.sat or any(not obj.lower().eq(obj.upper()) for obj in objectives):
        raise ValueError("Calcul indéterminé.")
    model = solver.model()
    def values(row: list) -> list[int]:
        return [model.eval(expr).as_long() for expr in row]
    return dict(uses=list(map(values, uses)), buys=list(map(values, buys)),
                cost=model.eval(cost).as_long(), missing=values(missing))


def funding_plan(scan: PlanningData, target: Triple, groups: list[dict]) -> dict:
    goal = tuple(min(need, max(cap, stock)) for need, cap, stock in
                 zip(target, scan.capacities, scan.stocks))
    full = optimize(scan, groups, target, None)
    affordable = full["cost"] <= scan.echoes
    current = full if affordable and goal == target else optimize(scan, groups, goal, scan.echoes)
    current["missing"] = [miss + need - limit for miss, need, limit in zip(current["missing"], target, goal)]
    possible = False if any(full["missing"]) or not affordable else (True if goal == target else None)
    return dict(echoes=scan.echoes, possible=possible, groups=groups,
                stocks=scan.stocks, capacities=scan.capacities, offers=scan.offers,
                additional=None if any(full["missing"]) or goal != target else max(0, full["cost"] - scan.echoes),
                **current)


def plan(scan: Snapshot, target: Triple) -> dict:
    return dict(planet=scan.planet, **funding_plan(scan, target, chest_groups(scan)))


class WorkshopOffer(Offer):
    usable: Amount


class WorkshopPlan(PlanningData):
    resources: Triple
    offers: tuple[WorkshopOffer, WorkshopOffer, WorkshopOffer, WorkshopOffer]


def workshop_plan(data: WorkshopPlan) -> dict:
    groups = [dict(usable=item.usable, gains=item.gains) for item in data.offers]
    return funding_plan(data, data.resources, groups)


def possible(scan: Snapshot, target: Triple) -> bool | None:
    return plan(scan, target)["possible"]


class PlanetStock(BaseModel):
    capacities: Triple
    id: str
    name: str
    stocks: Triple


class WorkshopSnapshot(Snapshot):
    active: str
    planets: list[PlanetStock]


async def workshop_read(bot, mode: str) -> list | dict:
    reason = bot.supervisor.game_blocker()
    if reason or bot.work.locked():
        raise HTTPException(409, detail=reason or "Une opération est en cours.")
    try:
        async with bot.work:
            data = await asyncio.wait_for(bot._page.evaluate(SCAN, mode), 20)
        if mode == "planets":
            return data
        scan = WorkshopSnapshot.model_validate(data)
        offers = {item.hours: item for item in scan.offers}
        if set(offers) != {1, 6, 12, 24}:
            raise ValueError("Offres de la Fédération incomplètes.")
        owned: Counter[str] = Counter()
        for item in scan.inventory:
            owned[item.type] += item.quantity
        return dict(planets=scan.planets, active=scan.active, offers=offers, echoes=scan.echoes,
                    limits={hours: scan.limits[hours] for hours in (6, 24)},
                    inventory=dict(h1=owned["resource_chest_1h"], h6=owned["resource_chest_6h"],
                                   h12=owned["resource_chest_12h"], h24=owned["resource_chest"]))
    except (BrowserError, TimeoutError, ValueError, KeyError) as exc:
        raise HTTPException(502, detail="Lecture des données de jeu incomplète.") from exc


def install_chests(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    @app.post("/api/tools/chests/workshop/plan")
    async def calculate_workshop(data: WorkshopPlan, request: Request) -> dict:
        check_origin(request)
        try:
            return await asyncio.to_thread(workshop_plan, data)
        except ValueError as exc:
            raise HTTPException(503, detail="Le coût minimal n’a pas pu être déterminé.") from exc

    @app.get("/api/tools/chests/planets")
    async def planets(request: Request) -> list:
        check_origin(request)
        return await workshop_read(bot, "planets")

    @app.post("/api/tools/chests/workshop")
    async def workshop(request: Request) -> dict:
        check_origin(request)
        return await workshop_read(bot, "atelier")

    @app.post("/api/tools/chests/scan")
    async def scan_chests(target: Target, request: Request) -> dict:
        check_origin(request)
        reason = bot.supervisor.game_blocker()
        if reason or bot.work.locked():
            raise HTTPException(409, detail=reason or "Une opération est en cours.")
        try:
            async with bot.work:
                raw = await asyncio.wait_for(bot._page.evaluate(SCAN), 20)
                snapshot = Snapshot.model_validate(raw)
                bot.chest_snapshot = snapshot
            answer = await asyncio.to_thread(plan, snapshot, target.resources)
        except (BrowserError, TimeoutError, ValueError, KeyError) as exc:
            raise HTTPException(502, detail="Relevé ou calcul incomplet. Impossible de conclure.") from exc
        return answer

    @app.post("/api/tools/chests/calculate")
    async def calculate(target: Target, request: Request) -> dict:
        check_origin(request)
        snapshot = getattr(bot, "chest_snapshot", None)
        if snapshot is None:
            raise HTTPException(409, detail="Scannez la planète pour obtenir un relevé.")
        try:
            return await asyncio.to_thread(plan, snapshot, target.resources)
        except ValueError as exc:
            raise HTTPException(502, detail="Calcul indéterminé.") from exc

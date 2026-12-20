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
    cost: Annotated[Amount, Field(gt=0)]
    gains: Triple


class Snapshot(BaseModel):
    planet: str
    inventory: list[Item]
    stocks: Triple
    capacities: Triple
    echoes: Amount
    offers: Annotated[list[Offer], Field(min_length=1)]
    gains: dict[int, Triple]
    limits: dict[int, Amount]


def possible(scan: Snapshot, target: Triple) -> bool | None:
    ctx = z3.Context()
    solver = z3.Solver(ctx=ctx)
    solver.set(timeout=8000)
    stock = list(scan.stocks)
    owned: Counter[str] = Counter()
    for item in scan.inventory:
        owned[item.type] += item.quantity
    for i, key in enumerate(("iron_chest", "crystal_chest", "ether_chest")):
        stock[i] += owned[key] * scan.gains[6][i]
    for hours, key in ((1, "resource_chest_1h"), (6, "resource_chest_6h"), (24, "resource_chest")):
        count = owned[key] if hours == 1 else min(owned[key], scan.limits[hours])
        uses = [z3.Int(f"coffre_{hours}_{i}", ctx) for i in range(3)]
        solver.add(sum(uses) <= count, *(use >= 0 for use in uses))
        stock = [value + use * gain for value, use, gain in zip(stock, uses, scan.gains[hours])]
    costs = []
    for index, offer in enumerate(scan.offers):
        for i, gain in enumerate(offer.gains):
            purchases = z3.Int(f"achat_{index}_{i}", ctx)
            solver.add(purchases >= 0)
            costs.append(purchases * offer.cost)
            stock[i] += purchases * gain
    solver.add(sum(costs) <= scan.echoes, *(stock[i] >= target[i] for i in range(3)))
    result = solver.check()
    if result == z3.unknown:
        raise ValueError("Calcul indéterminé.")
    if result == z3.unsat:
        return False
    if any(goal > max(current, cap) for goal, current, cap in zip(target, scan.stocks, scan.capacities)):
        return None
    return True


def install_chests(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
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
            answer = await asyncio.to_thread(possible, snapshot, target.resources)
        except (BrowserError, TimeoutError, ValueError, KeyError) as exc:
            raise HTTPException(502, detail="Relevé ou calcul incomplet. Impossible de conclure.") from exc
        return {"possible": answer, "planet": snapshot.planet, "echoes": snapshot.echoes}

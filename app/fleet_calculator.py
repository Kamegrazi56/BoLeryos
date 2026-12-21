"""Relevé en lecture seule du chantier de la planète active."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from playwright.async_api import Error as BrowserError
from pydantic import BaseModel, Field, ValidationError

from .quest_seen import write_json

SCAN = Path(__file__).with_name("fleet_scan.js").read_text(encoding="utf-8")
Amount = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]
Percent = Annotated[float, Field(ge=0, le=100)]
Label = Annotated[str, Field(min_length=1)]


class Component(BaseModel):
    id: Label
    name: Label
    cost: tuple[Amount, Amount, Amount]


class Ship(Component):
    timeMs: Annotated[Amount, Field(gt=0)]
    parts: dict[Label, Annotated[Amount, Field(gt=0)]] = Field(min_length=1)


class FleetReport(BaseModel):
    planet: Label
    globalPct: Percent
    localPct: Percent
    models: list[Ship]
    components: list[Component]


class FleetReportStore:
    def __init__(self, data_dir: str | None) -> None:
        self.path = Path(data_dir) / "fleet_report.json" if data_dir else None
        self.current: FleetReport | None = None

    def read(self) -> FleetReport | None:
        if self.path is None:
            return self.current
        try:
            return FleetReport.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return None

    def save(self, report: FleetReport) -> None:
        if self.path and write_json(self.path, report.model_dump()):
            raise OSError("Écriture du relevé impossible.")
        self.current = report


def install_fleet_calculator(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    def response(report: FleetReport | None) -> JSONResponse:
        return JSONResponse(report.model_dump() if report else None, headers={"Cache-Control": "no-store"})

    @app.get("/api/tools/fleet")
    async def fleet_report() -> JSONResponse:
        try:
            return response(bot.fleet_report.read())
        except (OSError, ValidationError) as exc:
            raise HTTPException(500, detail="Impossible de lire le dernier relevé.") from exc

    @app.post("/api/tools/fleet/scan")
    async def fleet_scan(request: Request) -> JSONResponse:
        check_origin(request)
        reason = bot.supervisor.game_blocker()
        if reason or bot.work.locked():
            raise HTTPException(409, detail=reason or "Une opération est en cours. Réessayez dans un instant.")
        async with bot.work:
            try:
                raw = await asyncio.wait_for(bot._page.evaluate(SCAN), timeout=15)
                report = FleetReport.model_validate(raw)
                bot.fleet_report.save(report)
            except (BrowserError, TimeoutError, ValidationError) as exc:
                raise HTTPException(502, detail="Données du chantier incomplètes ou illisibles.") from exc
            except OSError as exc:
                raise HTTPException(500, detail="Impossible d’enregistrer le relevé.") from exc
        return response(report)

"""Réglages propres à chaque instance et commandes de Fleet Save."""

from __future__ import annotations

import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from . import planning
from .fleets import parse_local


class SaveSettings(BaseModel):
    planets: list[str] = Field(default_factory=list, max_length=2)
    combat: list[str]
    carriers: list[str]
    minutes: int = Field(strict=True, ge=0, le=10080)
    play: dict

    @field_validator("play")
    @classmethod
    def validate_play(cls, value: dict) -> dict:
        try:
            return planning.validate({"enabled": True, "days": value.get("days", {})})
        except planning.PlanningError as exc:
            raise ValueError(" ".join(exc.errors)) from exc

    @model_validator(mode="after")
    def check_choices(self) -> SaveSettings:
        names = self.combat + self.carriers
        if not names or len(set(names)) != len(names) or (self.planets and len(set(self.planets)) != 2):
            raise ValueError("Choisissez au moins un vaisseau sans doublon et deux planètes distinctes en mode fixe.")
        return self


class SaveStore:
    def __init__(self, folder: str | None) -> None:
        self.path = Path(folder) / "fleet_save.json" if folder else None
        self.settings: SaveSettings | None = None
        self.error = ""
        if self.path and self.path.exists():
            try:
                self.settings = SaveSettings.model_validate_json(self.path.read_bytes())
            except (OSError, ValidationError):
                self.error = "Réglages Fleet Save illisibles. Enregistrez-les à nouveau."

    def replace(self, settings: SaveSettings) -> None:
        if self.path:
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as tmp:
                tmp.write(settings.model_dump_json().encode())
            os.replace(tmp.name, self.path)
        self.settings = settings
        self.error = ""


class Departure(BaseModel):
    origin: str
    settings: SaveSettings
    arrival: str = ""
    single: bool = False


def install_fleet_save(app: FastAPI, bot, check: Callable) -> None:
    @app.get("/api/fleet-save")
    async def get() -> JSONResponse:
        store = bot.fleet_save.config
        return JSONResponse({"settings": store.settings.model_dump() if store.settings else None,
                             "error": store.error, "planets": list(bot.fleet_save.planets()),
                             "ships": bot.transport_ships.known_names()}, headers={"Cache-Control": "no-store"})

    @app.put("/api/fleet-save")
    async def save(request: Request, body: SaveSettings) -> dict:
        check(request)
        if not set(body.planets) <= bot.fleet_save.planets().keys():
            raise HTTPException(422, "Planète inconnue. Relancez le scan des planètes.")
        if not set(body.combat + body.carriers) <= set(bot.transport_ships.known_names()):
            raise HTTPException(422, "Vaisseau inconnu. Relancez le scan des vaisseaux.")
        try:
            bot.fleet_save.config.replace(body)
            bot.fleet_save.uncertain.clear()
        except OSError as exc:
            raise HTTPException(503, "Enregistrement impossible sur le disque.") from exc
        bot.scheduler.wake("fleet_save")
        return {"message": "Réglages enregistrés."}

    @app.post("/api/fleet-save/departure")
    async def depart(request: Request, body: Departure) -> dict:
        check(request)
        if body.settings != bot.fleet_save.config.settings or body.origin not in (body.settings.planets or bot.fleet_save.planets()):
            raise HTTPException(409, "Enregistrez d’abord ces réglages.")
        if body.settings.planets and (body.arrival or body.single):
            raise HTTPException(422, "Options réservées au mode automatique.")
        if body.single and len(body.settings.combat + body.settings.carriers) != 1:
            raise HTTPException(422, "Sélectionnez un seul modèle pour ce départ.")
        try:
            requested = parse_local(body.arrival) if body.arrival else None
        except ValueError as exc:
            raise HTTPException(422, "Heure d’arrivée illisible.") from exc
        if requested is not None and requested <= time.time():
            raise HTTPException(422, "L’heure d’arrivée doit être future.")
        if bot.work.locked() or bot.supervisor.game_blocker():
            raise HTTPException(409, "Jeu indisponible ou bot occupé. Réessayez dans un instant.")
        async with bot.work:
            return {"message": await bot.fleet_save.run_pass(manual=body.origin, requested=requested, single=body.single)}

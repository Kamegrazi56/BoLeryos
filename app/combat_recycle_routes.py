"""Routes de l'onglet « Recyclage de combat » : réglages, suivi des combats repérés, lecture des Capteurs à la demande.

Elles parlent à `bot`, le mandataire de l'instance visée par la requête (voir `instance_routing.py`).
"""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .combat_recycle import CombatRecycleError

NO_STORE = {"Cache-Control": "no-store"}


class CombatRecycleSettingsRequest(BaseModel):
    delay_s: int = Field(ge=0, le=100_000)
    solo: bool
    defense: bool
    scan_minutes: int = Field(ge=0, le=100_000)


class GroupRequest(BaseModel):
    choice_id: str
    coords: str


def combat_payload(bot, message: str = "") -> dict:
    store = bot.combat_recycle_store
    state = store.state()
    return {"settings": store.get(), "enabled": bot.combat_recycle.enabled(), "persistent": store.persistent, "busy": bot.combat_recycle.busy,
            "groups": bot.combat_recycle.groups, "planets": bot.combat_recycle.own_planets(),
            "jobs": state["jobs"], "last_scan_at": state["last_scan_at"], "scan_note": state["scan_note"], "message": message}


def install_combat_recycle(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    @app.get("/api/combat-recycle")
    async def api_combat():
        return JSONResponse(combat_payload(bot), headers=NO_STORE)

    @app.put("/api/combat-recycle")
    async def api_combat_put(body: CombatRecycleSettingsRequest, request: Request):
        check_origin(request)
        try:
            bot.combat_recycle_store.replace(body.model_dump())
        except CombatRecycleError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(combat_payload(bot), headers=NO_STORE)

    @app.post("/api/combat-recycle/scan")
    async def api_combat_scan(request: Request):
        """Bouton « Lire les Capteurs maintenant » (lecture seule)."""
        check_origin(request)
        return JSONResponse(combat_payload(bot, await bot.combat_recycle.scan_now()), headers=NO_STORE)

    @app.post("/api/combat-recycle/groups/scan")
    async def api_group_scan(request: Request) -> JSONResponse:
        check_origin(request)
        return JSONResponse(combat_payload(bot, await bot.combat_recycle.scan_now(groups=True)), headers=NO_STORE)

    @app.post("/api/combat-recycle/groups")
    async def api_group_program(body: GroupRequest, request: Request) -> JSONResponse:
        check_origin(request)
        try:
            message = bot.combat_recycle.program_group(body.choice_id, body.coords)
        except CombatRecycleError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(combat_payload(bot, message), headers=NO_STORE)

    @app.delete("/api/combat-recycle/pending")
    async def api_combat_clear(request: Request):
        """Bouton « Annuler les recyclages en attente » : ils restent dans le suivi, marqués « annulé »."""
        check_origin(request)
        count = bot.combat_recycle_store.cancel_pending()
        message = f"{count} recyclage(s) en attente annulé(s)." if count else "Aucun recyclage en attente."
        return JSONResponse(combat_payload(bot, message), headers=NO_STORE)

"""Routes de l'onglet « Fonderie » : réglages (délai, cible), reconnaissance de l'attaque groupée, scan des recycleurs, sélection, programmation.

Elles parlent à `bot`, le mandataire de l'instance visée par la requête (voir `instance_routing.py`).
"""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .foundry import FoundryError

NO_STORE = {"Cache-Control": "no-store"}


class FoundrySettingsRequest(BaseModel):
    delay_s: int = Field(ge=0, le=100_000)
    target: str = Field(default="", max_length=20)  # coordonnées de la cible, saisies par le joueur (« B18 55 83 »)


class FoundrySelectionRequest(BaseModel):
    # {planète: {« Recycleur I » | « Recycleur II »: nombre}} ; les valeurs invalides sont ignorées par le magasin.
    selection: dict[str, dict[str, int]] = Field(default_factory=dict, max_length=200)


def foundry_payload(bot, message: str = "") -> dict:
    store = bot.foundry_store
    state = store.state()
    return {"settings": store.get(), "enabled": bot.foundry.enabled(), "persistent": store.persistent, "busy": bot.foundry.busy,
            "operation": state["operation"], "scan": state["scan"], "selection": state["selection"], "armed": state["armed"],
            "result": state["result"], "message": message}


def install_foundry(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    @app.get("/api/foundry")
    async def api_foundry():
        return JSONResponse(foundry_payload(bot), headers=NO_STORE)

    @app.put("/api/foundry")
    async def api_foundry_put(body: FoundrySettingsRequest, request: Request):
        check_origin(request)
        try:
            bot.foundry_store.replace(body.model_dump())
        except FoundryError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(foundry_payload(bot), headers=NO_STORE)

    @app.post("/api/foundry/recognize")
    async def api_foundry_recognize(request: Request):
        """Bouton « Reconnaître l'attaque groupée » : lit Opérations (lecture seule)."""
        check_origin(request)
        message = await bot.foundry.recognize("bouton")
        return JSONResponse(foundry_payload(bot, message), headers=NO_STORE)

    @app.post("/api/foundry/scan")
    async def api_foundry_scan(request: Request):
        """Bouton « Scanner les recycleurs » : stock de chaque planète (lecture seule)."""
        check_origin(request)
        message = await bot.foundry.scan("bouton")
        return JSONResponse(foundry_payload(bot, message), headers=NO_STORE)

    @app.put("/api/foundry/selection")
    async def api_foundry_selection(body: FoundrySelectionRequest, request: Request):
        check_origin(request)
        bot.foundry_store.set_selection(body.selection)
        return JSONResponse(foundry_payload(bot), headers=NO_STORE)

    @app.post("/api/foundry/arm")
    async def api_foundry_arm(request: Request):
        check_origin(request)
        return JSONResponse(foundry_payload(bot, await bot.foundry.arm()), headers=NO_STORE)

    @app.delete("/api/foundry/arm")
    async def api_foundry_disarm(request: Request):
        check_origin(request)
        return JSONResponse(foundry_payload(bot, bot.foundry.disarm()), headers=NO_STORE)

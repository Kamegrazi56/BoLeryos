"""Routes de l'interface pour le pilotage par Discord : lire l'état, enregistrer les réglages, oublier le jeton.

Ces réglages sont ceux de l'application entière (pas d'une instance) : les routes ne passent donc pas par `bot`.
Le jeton se saisit mais ne se relit jamais (voir `discord_store.py`).
"""

from __future__ import annotations

import time
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr

from .discord_commands import CommandRunner
from .discord_gateway import DiscordService
from .discord_store import DiscordSettingsError, DiscordStore
from .instance_manager import LOBBY_ID, InstanceManager

NO_STORE = {"Cache-Control": "no-store"}


class DiscordRequest(BaseModel):
    # Clés absentes : valeurs inchangées. Un jeton absent ou vide garde le jeton actuel.
    enabled: bool | None = None
    token: SecretStr | None = Field(default=None, max_length=200)
    confirm: bool | None = None
    panel_channel: str | None = Field(default=None, max_length=40)  # "" : retire le panneau


def build_discord(data_dir: str | None, manager: InstanceManager) -> tuple[DiscordStore, DiscordService]:
    store = DiscordStore(data_dir)
    runner = CommandRunner(manager, lambda: store.get()["confirm"])
    service = DiscordService(store, runner)
    manager.message_sink = service.notify  # les alertes partent par message privé
    return store, service


def install_discord(app: FastAPI, store: DiscordStore, service: DiscordService, check_origin: Callable[[Request], None]) -> None:
    next_test = 0.0

    @app.post("/api/instances/{instance_id}/discord/test")
    async def test_alert(instance_id: str, request: Request) -> JSONResponse:
        nonlocal next_test
        check_origin(request)
        if instance_id == LOBBY_ID or not service.can_test_alert():
            raise HTTPException(409, "Il faut une instance de jeu et un seul propriétaire Discord connecté.")
        bot = app.state.manager.resolve(instance_id)
        if time.monotonic() < next_test:
            raise HTTPException(429, "Un seul test Discord toutes les cinq minutes.")
        next_test = time.monotonic() + 300
        if not await bot.scheduler.test_failure_alert():
            raise HTTPException(502, "Envoi du test non confirmé par Discord.")
        return JSONResponse({"accepted": True}, headers=NO_STORE)

    def payload() -> dict:
        return {"settings": store.get(), "status": service.status()}

    @app.get("/api/discord")
    async def api_discord():
        return JSONResponse(payload(), headers=NO_STORE)

    @app.put("/api/discord")
    async def api_discord_put(body: DiscordRequest, request: Request):
        check_origin(request)
        patch = body.model_dump(exclude_none=True)
        if "token" in patch:
            patch["token"] = body.token.get_secret_value()
        try:
            store.update(patch)
        except DiscordSettingsError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        await service.apply()  # le client repart avec les nouveaux réglages
        return JSONResponse(payload(), headers=NO_STORE)

    @app.delete("/api/discord/token")
    async def api_discord_forget(request: Request):
        check_origin(request)
        try:
            store.forget_token()
        except DiscordSettingsError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        await service.apply()
        return JSONResponse(payload(), headers=NO_STORE)

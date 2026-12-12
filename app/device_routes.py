"""Routes de l'onglet « Appareils spé » : liste de lignes, effectifs de chaque appareil sur chaque planète, relevé à la demande.

Même forme que l'onglet Composants (voir `main.py`) ; `bot` est le mandataire de l'instance visée par la requête.
"""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .devices import DEVICES
from .quantities import LineError

NO_STORE = {"Cache-Control": "no-store"}


class DeviceLine(BaseModel):
    item: str = Field(max_length=200)
    mode: str = Field(max_length=10)
    amount: int = Field(default=0, ge=0, le=10**12)
    planets: list[str] = Field(default_factory=list, max_length=200)
    repeat: bool = True


class DevicesRequest(BaseModel):
    queue: list[DeviceLine] = Field(default_factory=list, max_length=500)


def _inventory(bot) -> dict:
    """{"counts": {planète: {id: effectif}}, date, origine, erreur, relevé en cours}."""
    return {**bot.device_counts.get(), "reading": bot.device_producer.reading}


def install_devices(app: FastAPI, bot, check_origin: Callable[[Request], None], known_planets: Callable[[], list[str]]) -> None:
    @app.get("/api/devices")
    async def api_devices():
        return JSONResponse(
            {
                "settings": bot.devices.get(),
                "devices": [{"id": d.id, "label": d.label, "group": d.group} for d in DEVICES],
                "planets": known_planets(),
                "persistent": bot.devices.persistent,
                "inventory": _inventory(bot),
            },
            headers=NO_STORE,
        )

    @app.post("/api/devices/inventory/refresh")
    async def api_devices_inventory_refresh(request: Request):
        """Relit tout de suite les effectifs d'appareils de chaque planète (page Appareils spécialisés, lecture seule)."""
        check_origin(request)
        await bot.device_producer.survey("manuel")
        return JSONResponse({"inventory": _inventory(bot)}, headers=NO_STORE)

    @app.put("/api/devices")
    async def api_devices_put(body: DevicesRequest, request: Request):
        check_origin(request)

        def known() -> list[str]:  # une ligne déjà enregistrée (planète disparue du scan) ne bloque pas l'enregistrement suivant
            saved = [p for ln in bot.devices.get()["queue"] for p in ln["planets"]]
            return list(dict.fromkeys(known_planets() + saved))

        try:
            saved = bot.devices.replace(body.model_dump(), known)
        except LineError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse({"settings": saved}, headers=NO_STORE)

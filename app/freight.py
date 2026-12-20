"""Lecture du fret unitaire des appareils spécialisés pour les outils."""

from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request
from playwright.async_api import Error as BrowserError

from .planets import GameUiError, Interrupted

DEVICES = {
    "recycleur-ii": ("Recycleur II",),
    "transporteur-ii": ("Transporteur II", "Grand Transporteur"),
}


def install_freight(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    @app.post("/api/tools/freight/{device}")
    async def freight(device: str, request: Request) -> dict[str, int]:
        check_origin(request)
        names = DEVICES.get(device)
        if not names:
            raise HTTPException(404, detail="Appareil inconnu.")
        reason = bot.supervisor.game_blocker()
        if reason or bot.work.locked():
            raise HTTPException(409, detail=reason or "Une opération est en cours. Réessaie dans un instant.")
        try:
            async with bot.work:
                values = await bot.transporter.read_device_frets(names)
        except Interrupted as exc:
            raise HTTPException(409, detail="Lecture interrompue.") from exc
        except (GameUiError, BrowserError, TimeoutError) as exc:
            raise HTTPException(502, detail="Lecture des appareils spécialisés impossible.") from exc
        for name in names:
            if name in values:
                return {"fret": values[name]}
        raise HTTPException(502, detail=f"Fret du {names[-1]} introuvable.")

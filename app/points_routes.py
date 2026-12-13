"""Routes des points du compte (courbe de l'Accueil) : historique jour par jour et relevé à la demande.

`bot` est le mandataire de l'instance visée par la requête (`/api/i/<instance>/points`).
"""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

NO_STORE = {"Cache-Control": "no-store"}


def _summary(bot) -> dict:
    return {**bot.account_points.get(), "reading": bot.points_reader.reading, "persistent": bot.account_points.persistent}


def install_points(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    @app.get("/api/points")
    async def api_points():
        """Un relevé par jour (points, classement), du plus ancien au plus récent, et la raison du dernier échec éventuel."""
        return JSONResponse(_summary(bot), headers=NO_STORE)

    @app.post("/api/points/refresh")
    async def api_points_refresh(request: Request):
        """Relit tout de suite les points sur la page « Vue d'ensemble » (lecture seule ; le bot doit être dans une partie)."""
        check_origin(request)
        await bot.points_reader.refresh("manuel")
        return JSONResponse(_summary(bot), headers=NO_STORE)

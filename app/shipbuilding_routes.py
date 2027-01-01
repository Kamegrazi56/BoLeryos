"""API du panneau Construction vaisseaux. Une modification ne remplace jamais les autres lignes."""

from collections.abc import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .planets import GameUiError, Interrupted
from .shipbuilding import Change


def install_shipbuilding(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    def response() -> JSONResponse:
        try:
            return JSONResponse(bot.workshop.payload(), headers={"Cache-Control": "no-store"})
        except OSError as exc:
            raise HTTPException(500, detail=str(exc)) from exc

    @app.get("/api/shipbuilding")
    async def read_orders() -> JSONResponse:
        return response()

    @app.put("/api/shipbuilding")
    async def edit_order(body: Change, request: Request) -> JSONResponse:
        check_origin(request)
        try:
            bot.workshop.change(body)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, detail=str(exc)) from exc
        return response()

    @app.post("/api/shipbuilding/scan")
    async def scan(request: Request) -> JSONResponse:
        check_origin(request)
        reason = bot.supervisor.game_blocker()
        if reason or bot.work.locked():
            raise HTTPException(409, detail=reason or "Une opération est en cours. Réessayez dans un instant.")
        async with bot.work:
            try:
                await bot.workshop.scan(bot.workshop.scope(), "manuel")
            except (Interrupted, ValueError) as exc:
                raise HTTPException(409, detail=str(exc)) from exc
            except GameUiError as exc:
                raise HTTPException(502, detail=f"Scan impossible. {exc}") from exc
            except OSError as exc:
                raise HTTPException(500, detail=str(exc)) from exc
        return response()

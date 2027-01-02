"""API du panneau Construction vaisseaux. Une modification ne remplace jamais les autres lignes."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .instance_routing import BotProxy
from .planets import GameUiError, Interrupted
from .shipbuilding import AssemblyChange, Change, Launch

if TYPE_CHECKING:
    from .bot import BotSession


def _response(bot: BotSession, **extra: str) -> JSONResponse:
    try:
        return JSONResponse({**bot.workshop.payload(), **extra}, headers={"Cache-Control": "no-store"})
    except OSError as exc:
        raise HTTPException(500, detail=str(exc)) from exc


async def _use_game(bot: BotSession, launch: Launch | None = None) -> JSONResponse:
    reason = bot.supervisor.game_blocker()
    if reason or bot.work.locked():
        raise HTTPException(409, detail=reason or "Une opération est en cours. Réessayez dans un instant.")
    async with bot.work:
        try:
            if launch is None:
                await bot.workshop.scan(bot.workshop.scope(), "manuel")
                return _response(bot)
            result = await bot.workshop.run_once(launch)
        except (GameUiError, Interrupted, ValueError, OSError) as exc:
            code = 502 if isinstance(exc, GameUiError) else 500 if isinstance(exc, OSError) else 409
            message = str(exc)
            if launch is not None:
                message = f"Lancement interrompu. {exc}"
                bot.log(message, "warn", event=True, kind="failure", feature="ships")
            elif isinstance(exc, GameUiError):
                message = f"Scan impossible. {exc}"
            raise HTTPException(code, detail=message) from exc
        return _response(bot, result=result)


def install_shipbuilding(app: FastAPI, bot: BotProxy, check_origin: Callable[[Request], None]) -> None:
    @app.get("/api/shipbuilding")
    async def read_orders() -> JSONResponse:
        return _response(bot.target())

    def edit(body: Change | AssemblyChange, request: Request) -> JSONResponse:
        check_origin(request)
        session = bot.target()
        try:
            session.workshop.change(body)
        except ValueError as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, detail=str(exc)) from exc
        return _response(session)

    @app.put("/api/shipbuilding")
    async def edit_order(body: Change, request: Request) -> JSONResponse:
        return edit(body, request)

    @app.put("/api/shipbuilding/assembly")
    async def edit_assembly(body: AssemblyChange, request: Request) -> JSONResponse:
        return edit(body, request)

    @app.post("/api/shipbuilding/run")
    async def run(body: Launch, request: Request) -> JSONResponse:
        check_origin(request)
        return await _use_game(bot.target(), body)

    @app.post("/api/shipbuilding/scan")
    async def scan(request: Request) -> JSONResponse:
        check_origin(request)
        return await _use_game(bot.target())

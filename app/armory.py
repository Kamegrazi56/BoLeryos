"""Lecture de la tenue portée dans l’onglet de jeu de l’instance."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from playwright.async_api import Error as BrowserError

from .instance_routing import BotProxy
from .instances import slugify

SCAN = Path(__file__).with_name("armory_scan.js").read_text(encoding="utf-8")
SLOTS = 6
COLLECTIONS = 5


def outfit_parts(equipped: object) -> list[list[int]]:
    """Le jeu numérote les six emplacements de chaque collection à partir de zéro."""
    if not isinstance(equipped, list) or not 1 <= len(equipped) <= SLOTS:
        raise ValueError("Tenue absente ou illisible.")
    parts = [[-1, 0] for _ in range(SLOTS)]
    for piece in equipped:
        if not isinstance(piece, list) or len(piece) != 2:
            raise ValueError("Pièce illisible.")
        model, rank = piece
        if type(model) is not int or not 0 <= model < SLOTS * COLLECTIONS:
            raise ValueError("Modèle de pièce inconnu.")
        if type(rank) is not int or not 1 <= rank <= 5:
            raise ValueError("Rareté de pièce inconnue.")
        collection, slot = divmod(model, SLOTS)
        if parts[slot][0] != -1:
            raise ValueError("Plusieurs pièces pour le même emplacement.")
        parts[slot] = [collection, rank]
    return parts


def install_armory(app: FastAPI, bot: BotProxy, check_origin: Callable[[Request], None]) -> None:
    @app.post("/api/tools/armory/scan")
    async def scan(request: Request) -> JSONResponse:
        check_origin(request)
        session = bot.target()
        reason = session.supervisor.game_blocker()
        if reason or session.work.locked():
            raise HTTPException(409, detail=reason or "Une opération est en cours. Réessayez dans un instant.")
        async with session.work:
            page = session._page
            universe = slugify(session.supervisor.prefs.get()["universe"])
            path = urlsplit(page.url).path
            if universe and not path.startswith(f"/game/{universe}/"):
                raise HTTPException(409, detail="Vérifiez l’univers affiché dans le jeu.")
            try:
                equipped = await asyncio.wait_for(page.evaluate(SCAN), timeout=10)
            except (BrowserError, TimeoutError) as exc:
                raise HTTPException(502, detail="Lecture de la tenue impossible. Réessayez dans un instant.") from exc
            if session._page is not page or session.supervisor.game_blocker() or urlsplit(page.url).path != path:
                raise HTTPException(409, detail="La page du jeu a changé. Relancez le scan.")
            if equipped == []:
                raise HTTPException(409, detail="Aucune pièce équipée. Vos tenues sont conservées.")
            try:
                parts = outfit_parts(equipped)
            except ValueError as exc:
                raise HTTPException(502, detail="Tenue illisible. Vos tenues sont conservées.") from exc
        return JSONResponse({"parts": parts}, headers={"Cache-Control": "no-store"})

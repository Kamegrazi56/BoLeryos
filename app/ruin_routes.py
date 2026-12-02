"""Routes de l'onglet « Ruines » : réglages, état de la vague, bouton « La vague est apparue », relecture des règles.

Elles parlent à `bot`, le mandataire de l'instance visée par la requête (voir `instance_routing.py`).
"""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .ruins import RuinError, expected_window

NO_STORE = {"Cache-Control": "no-store"}


class RuinRequest(BaseModel):
    # Clés absentes : valeurs inchangées.
    unit: str | None = Field(default=None, max_length=10)
    mode: str | None = Field(default=None, max_length=10)
    count: int | None = Field(default=None, ge=0, le=1_000_000)
    margin_s: int | None = Field(default=None, ge=0, le=100_000)
    check_every: int | None = Field(default=None, ge=0, le=100_000)
    cadence_auto: bool | None = None
    cadence_min: int | None = Field(default=None, ge=0, le=100_000)
    cadence_max: int | None = Field(default=None, ge=0, le=100_000)


def ruins_payload(bot) -> dict:
    """Réglages, vague en cours, dernière vague, règles lues dans le jeu et fenêtre où la prochaine vague est attendue."""
    settings, state = bot.ruins.get(), bot.ruins.state()
    wave = state["wave"] or {}
    done = wave.get("done", {})
    last = state["last_wave"]
    window = expected_window(settings, state["rules"], state["last_wave_at"])
    return {"settings": settings, "enabled": bot.ruiner.enabled(), "persistent": bot.ruins.persistent,
            "pending": state["pending"], "rules": state["rules"], "last_wave": last, "expected": window,
            "next_check": None if state["pending"] or not bot.ruiner.enabled() else bot.ruiner.next_due(),
            "wave": {"found": len(wave.get("found", [])), "launched": sum(1 for d in done.values() if d["status"] == "launched"),
                     "skipped": sum(1 for d in done.values() if d["status"] != "launched")} if wave else None,
            "scanning": bool(getattr(bot.ruiner, "reading", False))}


def install_ruins(app: FastAPI, bot, check_origin: Callable[[Request], None]) -> None:
    @app.get("/api/ruins")
    async def api_ruins():
        return JSONResponse(ruins_payload(bot), headers=NO_STORE)

    @app.put("/api/ruins")
    async def api_ruins_put(body: RuinRequest, request: Request):
        check_origin(request)
        patch = body.model_dump(exclude_unset=True)
        patch = {k: (None if k.startswith("cadence_") and not v and k != "cadence_auto" else v) for k, v in patch.items()}
        try:
            bot.ruins.replace({**bot.ruins.get(), **patch})
        except RuinError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(ruins_payload(bot), headers=NO_STORE)

    @app.post("/api/ruins/trigger")
    async def api_ruins_trigger(request: Request):
        """Bouton « La vague est apparue » : même effet que le pop-up du jeu."""
        check_origin(request)
        message = bot.ruiner.trigger("bouton")
        return JSONResponse({**ruins_payload(bot), "message": message}, headers=NO_STORE)

    @app.post("/api/ruins/rules")
    async def api_ruins_rules(request: Request):
        """Relit tout de suite les règles de l'événement (cadence, plafond de recycleurs, durée d'affichage)."""
        check_origin(request)
        message = await bot.ruiner.refresh_rules("manuel")
        return JSONResponse({**ruins_payload(bot), "message": message}, headers=NO_STORE)

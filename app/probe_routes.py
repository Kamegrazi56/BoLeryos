"""Routes du sondage automatique des Errants classés (section sous le scan, onglet Errants) : réglages, lancement, arrêt, séances et liste
des Errants retenus. Elles parlent à `bot`, le mandataire de l'instance visée par la requête (voir `instance_routing.py`)."""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .probe_store import METHODS, ProbeError, wanted_faction
from .spying import FACTIONS, RESOURCES

NO_STORE = {"Cache-Control": "no-store"}
MAX_SHOWN = 500  # lignes de la liste des Errants retenus envoyées à l'écran


class ProbeRequest(BaseModel):
    planet: str = Field(default="", max_length=200)
    count: int = Field(default=50, ge=0, le=100_000)
    method: str = Field(default="pilier", max_length=10)
    minimums: dict[str, int] = Field(default_factory=dict, max_length=3)
    delay_hours: int = Field(default=24, ge=0, le=100_000)
    factions: list[str] = Field(default_factory=lambda: list(FACTIONS), max_length=10)
    nearest_first: bool = False


class ProbeStartRequest(BaseModel):
    reuse: bool = False  # vrai : reprend aussi les cibles déjà sondées pendant le délai


class AttackedRequest(BaseModel):
    address: str = Field(max_length=100)
    attacked: bool = True


def probe_payload(bot, known_planets: list[str]) -> dict:
    settings = bot.probes.settings()
    entries = bot.errant_probe.entries(settings["planet"]) if settings["planet"] else []
    records = bot.probes.records()
    retained = bot.probes.retained()
    return {"settings": settings, "status": bot.errant_probe.status(), "planets": known_planets, "methods": METHODS,
            "resources": list(RESOURCES), "factions": {k: v for k, v in FACTIONS.items()}, "persistent": bot.probes.persistent,
            "bot_on": bot.scheduler.on, "sessions": list(reversed(bot.probes.sessions())), "retained": retained[:MAX_SHOWN],
            "counts": {"classified": len(entries), "in_factions": sum(1 for e in entries if wanted_faction(e, settings["factions"])), "available": bot.probes.available(entries), "probed": sum(1 for r in records.values() if r["status"] == "done" and not r.get("forgotten")),
                       "retained": len(retained)}}


def install_probes(app: FastAPI, bot, check_origin: Callable[[Request], None], known_planets: Callable[[], list[str]]) -> None:
    def payload() -> JSONResponse:
        return JSONResponse(probe_payload(bot, known_planets()), headers=NO_STORE)

    @app.get("/api/errants/probe")
    async def api_probe():
        return payload()

    @app.put("/api/errants/probe")
    async def api_probe_put(body: ProbeRequest, request: Request):
        check_origin(request)
        try:
            bot.probes.replace_settings(body.model_dump(), known_planets())
        except ProbeError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return payload()

    @app.post("/api/errants/probe/start")
    async def api_probe_start(request: Request, body: ProbeStartRequest | None = None):
        check_origin(request)
        refused = bot.errant_probe.start(reuse=bool(body and body.reuse))
        if refused:
            raise HTTPException(409, detail=refused)
        return payload()

    @app.post("/api/errants/probe/stop")
    async def api_probe_stop(request: Request):
        check_origin(request)
        bot.errant_probe.stop()
        return payload()

    @app.post("/api/errants/probe/reset")
    async def api_probe_reset(request: Request):
        """Vide la liste des Errants retenus et la mémoire des planètes déjà sondées (réglages et séances gardés)."""
        check_origin(request)
        if bot.errant_probe.running:
            raise HTTPException(409, detail="Un sondage est en cours : arrêtez-le avant de vider la liste.")
        bot.probes.clear_probed()
        return payload()

    @app.post("/api/errants/probe/clear-list")
    async def api_probe_clear_list(request: Request):
        """GRAZI-264 : vide seulement la liste des Errants retenus ; la mémoire des planètes déjà sondées est gardée."""
        check_origin(request)
        if bot.errant_probe.running:
            raise HTTPException(409, detail="Un sondage est en cours : arrêtez-le avant de vider la liste.")
        bot.probes.clear_list()
        return payload()

    @app.post("/api/errants/probe/clear-memory")
    async def api_probe_clear_memory(request: Request):
        """GRAZI-264 : oublie seulement les planètes déjà sondées (elles redeviennent sondables) ; la liste des retenus est gardée."""
        check_origin(request)
        if bot.errant_probe.running:
            raise HTTPException(409, detail="Un sondage est en cours : arrêtez-le avant de vider la mémoire.")
        bot.probes.clear_memory()
        return payload()

    @app.post("/api/errants/probe/attacked")
    async def api_probe_attacked(body: AttackedRequest, request: Request):
        check_origin(request)
        if not bot.probes.set_attacked(body.address, body.attacked):
            raise HTTPException(404, detail="Errant inconnu : il n'a pas été sondé.")
        return payload()

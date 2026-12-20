"""Routes de l'onglet « Évènement Fouilles » (GRAZI-289) : réglages, recherche de l'évènement, stratégie (calcul, modification),
planning de l'évènement (calcul) et plan prévu.

Elles parlent à `bot`, le mandataire de l'instance visée par la requête (voir `instance_routing.py`).
"""

from __future__ import annotations

import time
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import excavation_strategy as strategy_rules
from .excavation_event import after_event_night
from .excavation_plan import simulate
from .excavations import ExcavationError, slots

NO_STORE = {"Cache-Control": "no-store"}


class ExcavationEventRequest(BaseModel):
    enabled: bool | None = None  # le bot prend en compte l'évènement de Fouilles
    pre: bool | None = None  # Fouilles de 24 h la veille de l'ouverture
    margin_min: int | None = Field(default=None, ge=0, le=100_000)  # marge avant la fin de l'évènement
    schedule: dict | None = None  # planning propre aux Fouilles pendant l'évènement (format du planning général)
    arrival: str | None = Field(default=None, max_length=5)  # « HH:MM » : arrivée de la première vague ("" : défaut)


class StrategyEditRequest(BaseModel):
    lanes: list[dict] = Field(default_factory=list, max_length=50)  # [{"planet", "index", "items": [{"start", "hours"}]}]


def _context(bot, s: dict, known_planets: Callable[[], list[str]]) -> dict | None:
    """Ce qu'il faut pour calculer : évènement suivi, places suivies, Fouilles en cours. None : rien à calculer."""
    event = bot.excavations.event()
    if not event or not event.get("id") or not event.get("ends_at") or not s.get("event_auto", True):
        return None
    wanted = slots(s, known_planets())
    cap = bot.excavations.daily().get("max_active") or len(wanted)
    now = time.time()
    return {"event": event, "keys": strategy_rules.lane_keys(wanted, cap), "now": now,
            "running": [t for t in bot.excavations.tracked() if t.get("end", 0) > now]}


def plan_of(bot, s: dict, known_planets: Callable[[], list[str]]) -> dict | None:
    """Plan affiché : celui de la stratégie enregistrée (« strategy »), sinon un aperçu calculé à la volée (« preview »)."""
    ctx = _context(bot, s, known_planets)
    if ctx is None:
        return None
    saved = bot.excavations.strategy()
    if saved and saved.get("event_id") == ctx["event"]["id"]:
        night_starts = (it["start"] for lane in saved["lanes"] for it in lane["items"] if not it.get("launched"))
        needs_recalculation = any(after_event_night(t, ctx["event"]) > t for t in night_starts)
        return {**strategy_rules.evaluate(ctx["event"], saved, ctx["now"]), "now": ctx["now"], "source": "strategy",
                "computed_at": saved.get("computed_at"), "edited": bool(saved.get("edited")), "delay_s": saved.get("delay_s", 0),
                "cut": saved.get("cut"), "needs_recalculation": needs_recalculation}
    plan = None if bot.scheduler.store.ignores_planning("excavations") else bot.planning.get()
    own = s.get("event_schedule") or {}
    out = simulate(ctx["event"], ctx["running"], len(ctx["keys"]), bool(ctx["keys"] and ctx["keys"][0]["mira"]),
                   bot.excavations.mira_cut(), (s.get("delay_min") or 0) * 60, s.get("event_margin_min", 60) * 60,
                   s.get("event_pre", True), plan, ctx["now"], s.get("duration", 3), bool(s.get("long_sleep")),
                   own if own.get("enabled") else None, bot.excavations.event_arrival())
    return {**out, "now": ctx["now"], "source": "preview"}


def event_payload(bot, known_planets: Callable[[], list[str]], message: str = "") -> dict:
    s = bot.excavations.get()
    return {"enabled": s.get("event_auto", True), "pre": s.get("event_pre", True), "margin_min": s.get("event_margin_min", 60),
            "schedule": s.get("event_schedule"), "arrival": s.get("event_arrival", ""), "arrival_at": bot.excavations.event_arrival(),
            "event": bot.excavations.event(), "seen": bot.excavator.seen, "searching": bot.excavator.searching,
            "plan": plan_of(bot, s, known_planets), "message": message}


def install_excavation_event(app: FastAPI, bot, check_origin: Callable[[Request], None], known_planets: Callable[[], list[str]]) -> None:
    def reply(message: str = "") -> JSONResponse:
        return JSONResponse(event_payload(bot, known_planets, message), headers=NO_STORE)

    @app.get("/api/excavations/event")
    async def api_excavation_event():
        return reply()

    @app.put("/api/excavations/event")
    async def api_excavation_event_put(body: ExcavationEventRequest, request: Request):
        check_origin(request)
        patch = {"event_auto": body.enabled, "event_pre": body.pre, "event_margin_min": body.margin_min,
                 "event_schedule": body.schedule, "event_arrival": body.arrival}
        try:
            bot.excavations.set_event_settings({k: v for k, v in patch.items() if v is not None})
        except ExcavationError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return reply()

    @app.post("/api/excavations/event/search")
    async def api_excavation_event_search(request: Request):
        """Bouton « Rechercher l'évènement » : le bot ouvre la page Missions et retient le prochain évènement de Fouilles."""
        check_origin(request)
        await bot.excavator.search_event()
        return reply()

    @app.post("/api/excavations/event/strategy")
    async def api_strategy_compute(request: Request):
        """Bouton « Calculer la stratégie » : à partir de l'heure d'arrivée de la première vague, jour et nuit."""
        check_origin(request)
        s = bot.excavations.get()
        ctx = _context(bot, s, known_planets)
        if ctx is None or not ctx["keys"]:
            raise HTTPException(409, detail=["Aucun évènement suivi (ou Fouilles non réglées) : rien à calculer."])
        computed = strategy_rules.compute(ctx["event"], ctx["keys"], ctx["running"], bot.excavations.mira_cut(),
                                          (s.get("delay_min") or 0) * 60, s.get("event_margin_min", 60) * 60, s.get("event_pre", True),
                                          bot.excavations.event_arrival(), ctx["now"])
        bot.excavations.set_strategy(computed)
        bot.log("Fouilles : stratégie de l'évènement calculée.", event=True)
        return reply("Stratégie calculée et enregistrée : le bot la suivra.")

    @app.put("/api/excavations/event/strategy")
    async def api_strategy_edit(body: StrategyEditRequest, request: Request):
        """Stratégie modifiée par le joueur (durées, Fouilles retirées) : les départs suivants se recalent."""
        check_origin(request)
        saved = bot.excavations.strategy()
        if not saved:
            raise HTTPException(409, detail=["Calculez d'abord la stratégie."])
        try:
            bot.excavations.set_strategy(strategy_rules.edit(saved, body.lanes))
        except ValueError as exc:
            raise HTTPException(422, detail=[f"Stratégie refusée : {exc}."]) from exc
        bot.log("Fouilles : stratégie de l'évènement modifiée par le joueur.", event=True)
        return reply("Modifications enregistrées.")

    @app.delete("/api/excavations/event/strategy")
    async def api_strategy_clear(request: Request):
        check_origin(request)
        bot.excavations.set_strategy(None)
        return reply("Stratégie effacée : le bot revient à ses règles de choix.")

    @app.post("/api/excavations/event/schedule")
    async def api_schedule_compute(request: Request):
        """Bouton « Calculer le planning de l'évènement » : plages d'activité autour des départs prévus par la stratégie."""
        check_origin(request)
        saved = bot.excavations.strategy()
        if not saved:
            raise HTTPException(409, detail=["Calculez d'abord la stratégie."])
        try:
            bot.excavations.set_event_settings({"event_schedule": strategy_rules.schedule_from(saved, time.time())})
        except ExcavationError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return reply("Planning de l'évènement calculé à partir de la stratégie et enregistré.")

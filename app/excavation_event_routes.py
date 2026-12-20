"""Routes de l'onglet « Évènement Fouilles » (GRAZI-289) : réglages, recherche de l'évènement, stratégie (calcul, modification),
planning de l'évènement (calcul) et plan prévu.

Elles parlent à `bot`, le mandataire de l'instance visée par la requête (voir `instance_routing.py`).
"""

from __future__ import annotations

import time
from typing import Callable, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import excavation_strategy as strategy_rules
from .planning import PlanningError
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


class StrategyVersion(BaseModel):
    event_id: str
    computed_at: float
    revision: int


class StrategyItemRequest(StrategyVersion):
    planet: str
    index: int
    start: int = Field(ge=0, le=253402214400)


class StrategyAddRequest(StrategyItemRequest):
    hours: int


class StrategyMoveRequest(StrategyItemRequest):
    target: int = Field(ge=0, le=253402214400)
    reorder: bool = False


class DraftOperation(BaseModel):
    action: Literal["add", "remove", "move", "chain"]
    planet: str
    index: int
    start: int = Field(ge=0, le=253402214400)
    target: int | None = Field(default=None, ge=0, le=253402214400)
    hours: int | None = None
    reorder: bool = False
    position: int | None = Field(default=None, ge=0)
    first_available: bool = False


class StrategyDraft(StrategyVersion):
    operations: list[DraftOperation] = Field(max_length=500)
    specific: bool
    commit: bool = False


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


def plan_of(bot, s: dict, known_planets: Callable[[], list[str]], saved: dict | None = None) -> dict | None:
    """Plan affiché : celui de la stratégie enregistrée (« strategy »), sinon un aperçu calculé à la volée (« preview »)."""
    ctx = _context(bot, s, known_planets)
    if ctx is None:
        return None
    saved = saved or bot.excavations.strategy()
    if saved and saved.get("event_id") == ctx["event"]["id"]:
        night_starts = (it["start"] for lane in saved["lanes"] for it in lane["items"] if not it.get("launched"))
        needs_recalculation = not (saved.get("specific_hours") and (s.get("event_schedule") or {}).get("enabled")) and any(after_event_night(t, ctx["event"]) > t for t in night_starts)
        return {**strategy_rules.evaluate(ctx["event"], saved, ctx["now"]), "now": ctx["now"], "source": "strategy",
                "revision": saved.get("revision", 0), "computed_at": saved.get("computed_at"), "edited": bool(saved.get("edited")), "delay_s": saved.get("delay_s", 0),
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

    def current_strategy(body: StrategyVersion, request: Request) -> tuple[dict, dict, dict]:
        check_origin(request)
        saved = bot.excavations.strategy() or {}
        event = bot.excavations.event() or {}
        settings = bot.excavations.get()
        if (body.event_id != event.get("id") or body.event_id != saved.get("event_id")
                or body.computed_at != saved.get("computed_at") or body.revision != saved.get("revision", 0)
                or not settings.get("event_auto", True)):
            raise HTTPException(409, detail=["La stratégie a changé. Rechargez la frise."])
        return saved, event, settings

    @app.post("/api/excavations/event/strategy/draft")
    async def api_strategy_draft(body: StrategyDraft, request: Request):
        saved, event, settings = current_strategy(body, request)
        now = time.time()
        margin = settings.get("event_margin_min", 60) * 60
        try:
            for op in body.operations:
                if op.action == "chain":
                    if op.position is None:
                        raise ValueError("Choisissez la position sur la ligne.")
                    saved = strategy_rules.chain_move(saved, event, op.planet, op.index, op.start,
                                                      op.position, now, margin, body.specific)
                elif op.action == "move":
                    if op.target is None:
                        raise ValueError("Choisissez la destination.")
                    saved = strategy_rules.move(saved, event, op.planet, op.index, op.start, op.target,
                                                op.reorder, now, margin, body.specific, op.first_available)
                else:
                    if op.action == "add" and (op.hours is None or
                            (op.start < event["starts_at"] and not settings.get("event_pre", True))):
                        raise ValueError("Vérifiez la durée et les réglages de la veille.")
                    saved = strategy_rules.change_item(saved, event, op.planet, op.index, op.start,
                                                       op.hours if op.action == "add" else None, now, margin, body.specific)
            saved = {**saved, "specific_hours": body.specific}
            if not body.commit:
                return {"plan": plan_of(bot, settings, known_planets, saved)}
            schedule = {**strategy_rules.schedule_from(saved, now), "enabled": body.specific}
            bot.excavations.set_strategy(saved, schedule)
        except (PlanningError, ExcavationError) as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        except ValueError as exc:
            raise HTTPException(422, detail=[str(exc)]) from exc
        return reply("Stratégie enregistrée. Planning de l’évènement mis à jour.")

    @app.post("/api/excavations/event/strategy/add")
    async def api_strategy_add(body: StrategyAddRequest, request: Request):
        saved, event, settings = current_strategy(body, request)
        if body.start < event["starts_at"] and not settings.get("event_pre", True):
            raise HTTPException(422, detail=["Les fouilles de la veille sont désactivées."])
        try:
            updated = strategy_rules.change_item(saved, event, body.planet, body.index, body.start,
                                                 body.hours, time.time(), settings.get("event_margin_min", 60) * 60)
        except ValueError as exc:
            raise HTTPException(422, detail=[str(exc)]) from exc
        bot.excavations.set_strategy(updated)
        return reply("Fouille ajoutée. Recalculez le planning pour actualiser les plages.")

    @app.post("/api/excavations/event/strategy/remove")
    async def api_strategy_remove(body: StrategyItemRequest, request: Request):
        saved, event, _ = current_strategy(body, request)
        try:
            updated = strategy_rules.change_item(saved, event, body.planet, body.index, body.start, None, time.time(), 0)
        except ValueError as exc:
            raise HTTPException(422, detail=[str(exc)]) from exc
        bot.excavations.set_strategy(updated)
        return reply("Fouille supprimée. Recalculez le planning pour actualiser les plages.")

    @app.post("/api/excavations/event/strategy/move")
    async def api_strategy_move(body: StrategyMoveRequest, request: Request):
        saved, event, settings = current_strategy(body, request)
        try:
            updated = strategy_rules.move(saved, event, body.planet, body.index, body.start, body.target,
                                          body.reorder, time.time(), settings.get("event_margin_min", 60) * 60)
        except ValueError as exc:
            raise HTTPException(422, detail=[f"Déplacement refusé : {exc}."]) from exc
        bot.excavations.set_strategy(updated)
        return reply("Déplacement enregistré. Recalculez le planning de l’évènement pour actualiser ses plages.")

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

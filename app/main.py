"""Interface web du bot : connexion, vision du jeu et choix des actions."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr

from .account import Account
from .browser_host import BrowserHost
from .instance_manager import InstanceError, InstanceManager
from .instance_routing import BotProxy, InstanceScopeMiddleware
from .config import Settings, load_settings
from .discord_routes import build_discord, install_discord
from .components import COMPONENTS
from .constructions import BUILDINGS, ConstructionError
from .transports import MARGIN_STEP as TRANSPORT_MARGIN_STEP
from .transports import MAX_MARGIN as TRANSPORT_MAX_MARGIN
from .transports import TransportError
from .populations import POPULATIONS, PopulationError
from .researches import RESEARCHES, ResearchError
from .features import FEATURES, FeaturesError
from .quest_catalog import EXPLORATION_GAINS, LEVELS, NEVER_ACCEPTED, QUEST_TYPES, declared_view, nature_of
from .quest_seen import all_surveys, merge_seen
from .quest_settings import QuestSettingsError
from .quests import QuestScanRefused, preview as quest_preview
from .preferences import MAX_MENU_ENTRIES, MAX_UNIVERSE_LENGTH, PreferencesError
from .quantities import LineError
from .explorations import METHODS, PILLAR_UNITS, ExplorationError
from .excavations import DURATIONS as EXCAVATION_DURATIONS
from .excavations import DEFAULT_SETTINGS as EXCAVATION_DEFAULTS
from .excavations import slots as excavation_slots
from .excavation_plan import simulate as simulate_excavation_plan
from .excavations import MAX_TEAM as EXCAVATION_MAX_TEAM
from .excavations import UNITS as EXCAVATION_UNITS
from .excavations import ExcavationError
from .fleets import FleetError
from .fleets import when as fleet_when
from .pillars import ACTIONS as PILLAR_ACTIONS
from .pillars import PillarError
from .pillars import click_time as pillar_click_time
from .pillars import when as pillar_when
from .slots import LABELS as SLOT_LABELS
from .slots import SlotError
from .slots import need as slot_need
from .spying import FACTIONS as SPY_FACTIONS
from .alliance import AllianceError
from .minings import DRILLS as MINING_DRILLS
from .minings import MAX_MINERS as MINING_MAX_MINERS
from .minings import RESOURCES as MINING_RESOURCES
from .minings import MiningError
from .hackings import HackingError
from .probe_routes import install_probes
from .roi import build_rows
from .combat_recycle_routes import install_combat_recycle
from .device_routes import install_devices
from .points_routes import install_points
from .foundry_routes import install_foundry
from .ruin_routes import install_ruins
from .feature_hours import FEATURES as FEATURE_HOURS
from .feature_hours import FeatureHoursError
from .planning import DAY_LABELS as PLANNING_DAY_LABELS
from .pause import MAX_MINUTES, MIN_MINUTES, PauseError
from .planning import PlanningError
from .planning import describe as planning_describe
from .planning import state as planning_state
from .errants import ErrantError

STATIC_DIR = Path(__file__).parent / "static"
NO_STORE = {"Cache-Control": "no-store"}
WS_TICK = 0.25  # délai maximal entre deux envois du statut et du journal (secondes)
MIN_FRAME_INTERVAL = 0.04  # écart minimal entre deux images envoyées


NOVNC_DIR = Path("/usr/share/novnc")


class NoStoreStaticFiles(StaticFiles):
    """Fichiers JS/CSS jamais mis en cache : après une mise à jour du bot, le navigateur recharge les nouveaux."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response


class LoginRequest(BaseModel):
    # Libellé « identifiant » : le formulaire du jeu attend une adresse e-mail.
    identifier: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


class PreferencesRequest(BaseModel):
    # Clés absentes : valeurs inchangées (la page n'envoie que ce qu'elle modifie).
    universe: str | None = Field(default=None, max_length=MAX_UNIVERSE_LENGTH)
    engine: str | None = Field(default=None, max_length=20)  # moteur de l'instance (voir engine.py)
    login_delay: dict | None = None
    action_delay: dict | None = None  # pause entre deux actions dans le jeu
    menu_order: list[str] | None = Field(default=None, max_length=MAX_MENU_ENTRIES)  # ordre des onglets des Réglages


class FeatureRequest(BaseModel):
    # Clés absentes : valeurs inchangées.
    enabled: bool | None = None
    min_minutes: float | None = None
    max_minutes: float | None = None
    ignore_planning: bool | None = None  # « Fonctionner hors planning » : ignore le planning général


class PauseRequest(BaseModel):
    minutes: int = Field(ge=MIN_MINUTES, le=MAX_MINUTES)


class ConstructionLine(BaseModel):
    building: str = Field(max_length=60)
    level: int = Field(ge=0, le=100000)
    planet: str = Field(default="", max_length=60)  # vide : toutes les planètes visées ; sinon, objectif propre à cette planète


class ConstructionsRequest(BaseModel):
    planets: list[str] = Field(default_factory=list, max_length=200)  # vide : toutes les planètes
    queue: list[ConstructionLine] = Field(default_factory=list, max_length=500)  # une ligne par bâtiment et par planète
    modes: dict[str, str] = Field(default_factory=dict, max_length=500)  # planète (« » = toutes) → « any » (première possible) ou « order » (ordre de la liste)


class TransportRequest(BaseModel):
    enabled: bool = False
    donors: list[str] = Field(default_factory=list, max_length=50)
    method: str = Field(default="PILLARS", max_length=10)
    ships: list[str] = Field(default_factory=list, max_length=20)
    margin: float = Field(default=0.0, ge=0, le=TRANSPORT_MAX_MARGIN)


class TransportScanRequest(BaseModel):
    planets: list[str] | None = Field(default=None, max_length=50)  # planètes cochées à l'écran, pas encore enregistrées ; absent : les donneuses enregistrées


class ResearchLine(BaseModel):
    research: str = Field(max_length=60)
    level: int = Field(ge=0, le=100000)


class ResearchesRequest(BaseModel):
    planet: str = Field(default="", max_length=200)
    queue: list[ResearchLine] = Field(default_factory=list, max_length=200)


class PopulationLine(BaseModel):
    population: str = Field(max_length=60)
    mode: str = Field(max_length=10)
    amount: int = Field(default=0, ge=0, le=10**12)
    planets: list[str] = Field(default_factory=list, max_length=200)  # vide : toutes les planètes
    repeat: bool = True


class PopulationsRequest(BaseModel):
    queue: list[PopulationLine] = Field(default_factory=list, max_length=500)


class QuantityLine(BaseModel):
    item: str = Field(max_length=200)
    mode: str = Field(max_length=10)
    amount: int = Field(default=0, ge=0, le=10**12)
    planets: list[str] = Field(default_factory=list, max_length=200)
    repeat: bool = True


class QuantityRequest(BaseModel):
    queue: list[QuantityLine] = Field(default_factory=list, max_length=500)


class ExplorationSend(BaseModel):
    method: str = Field(default="PILLARS", max_length=10)
    composition: str = Field(default="model", max_length=10)
    model: str = Field(default="", max_length=200)
    units: dict[str, int] = Field(default_factory=dict, max_length=60)
    auto_units: list[str] = Field(default_factory=list, max_length=20, description="Unités autorisées du mode automatique")
    duration: int = Field(default=1, ge=0, le=100)


class ExplorationPlanet(BaseModel):
    name: str = Field(max_length=200)
    copies: int = Field(default=1, ge=0, le=100)  # expéditions simultanées
    send: ExplorationSend | None = None  # envoi propre à la planète (gardé en mémoire même si l'option est décochée)


class ExplorationRequest(ExplorationSend):
    copies: int = Field(default=1, ge=0, le=100)  # expéditions simultanées par planète avec « toutes les planètes »
    planets: list[ExplorationPlanet] = Field(default_factory=list, max_length=200)
    per_planet: bool = False


class ExcavationSend(BaseModel):  # durée + équipe d'une Fouille
    duration: int = Field(default=3, ge=0, le=100)
    units: dict[str, int] = Field(default_factory=dict, max_length=10)


class ExcavationPlanet(BaseModel):
    name: str = Field(max_length=200)
    copies: int = Field(default=1, ge=0, le=100)  # Fouilles simultanées
    fouilles: list[ExcavationSend] = Field(default_factory=list, max_length=20)  # réglages de la Fouille 1, 2, …


class ExcavationRequest(ExcavationSend):  # durée + équipe : l'envoi commun
    copies: int = Field(default=1, ge=0, le=100)  # Fouilles simultanées par planète avec « toutes les planètes »
    fouilles: list[ExcavationSend] = Field(default_factory=list, max_length=20)
    planets: list[ExcavationPlanet] = Field(default_factory=list, max_length=100)
    per_slot: bool = False
    mira: str = Field(default="", max_length=200)
    delay_min: int | None = Field(default=None, ge=0, le=100_000)
    delay_max: int | None = Field(default=None, ge=0, le=100_000)
    max_rt: float | None = Field(default=None, ge=0, le=2_000_000_000)  # coût maximum en RT d'une Fouille (None ou vide : aucun plafond)
    long_sleep: bool = False  # « Longue fouille pendant sommeil »
    sync: bool = True  # « Relancer ensemble » : les Fouilles de même durée partent et arrivent ensemble (GRAZI-254)
    event_auto: bool | None = None  # réglés dans l'onglet de l'évènement (GRAZI-289) ; absents : inchangés
    event_pre: bool | None = None
    event_margin_min: int | None = Field(default=None, ge=0, le=100_000)
    recheck_min: int = Field(default=30, ge=0, le=100_000)  # vérification de secours en minutes (0 : désactivée)
    recheck_kept_min: int = Field(default=30, ge=0, le=100_000)  # dernier délai choisi, gardé quand elle est désactivée


class ExcavationEventRequest(BaseModel):
    enabled: bool | None = None  # le bot prend en compte l'évènement de Fouilles (GRAZI-289)
    pre: bool | None = None  # Fouilles de 24 h la veille de l'ouverture
    margin_min: int | None = Field(default=None, ge=0, le=100_000)  # marge avant la fin de l'évènement
    schedule: dict | None = None  # planning propre aux Fouilles pendant l'évènement (format du planning général)


class SlotsRequest(BaseModel):
    reserve: int = Field(default=0, ge=0, le=1000)  # places de mission à toujours garder libres
    order: list[str] = Field(default_factory=list, max_length=10)  # priorité des fonctionnalités qui envoient des missions


class PillarChangeRequest(BaseModel):
    planet: str = Field(default="", max_length=200)
    action: str = Field(default="", max_length=10)  # open | close
    at: str = Field(default="", max_length=40)  # « AAAA-MM-JJTHH:MM », heure de Paris, heure où le changement est effectif


class FleetRecallRequest(BaseModel):
    fleet_id: str = Field(default="", max_length=40)
    at: str = Field(default="", max_length=40)  # « AAAA-MM-JJTHH:MM:SS », heure de Paris, heure où la flotte doit être rentrée


class FleetSettingsRequest(BaseModel):
    margin: int = Field(default=5, ge=0, le=1000)  # secondes d'avance du clic de rappel


class HackingRequest(BaseModel):
    planet: str = Field(default="", max_length=200)
    delay_min: int | None = Field(default=None, ge=0, le=100_000)
    delay_max: int | None = Field(default=None, ge=0, le=100_000)


class PlanningSlot(BaseModel):
    start: str = Field(default="", max_length=5)
    end: str = Field(default="", max_length=5)


class PlanningRequest(BaseModel):
    enabled: bool = False
    days: dict[str, list[PlanningSlot]] = Field(default_factory=dict, max_length=7)
    offset_min: int = Field(default=0, ge=0, le=10_000)
    offset_max: int = Field(default=0, ge=0, le=10_000)


class MiningRequest(BaseModel):
    planets: list[str] = Field(default_factory=list, max_length=200)
    resources: list[str] = Field(default_factory=list, max_length=3)
    drills: list[str] = Field(default_factory=lambda: ["foreuse"], max_length=2)
    miners: int = Field(default=200_000, ge=0, le=10_000_000)
    slots: int = Field(default=1, ge=0, le=100)
    delay_min: int | None = Field(default=None, ge=0, le=100_000)
    delay_max: int | None = Field(default=None, ge=0, le=100_000)


class QuestSettingsRequest(BaseModel):
    accept: list[str] = Field(default_factory=list, max_length=100)
    reroll: list[str] = Field(default_factory=list, max_length=100)
    levels_off: dict[str, list[str]] | None = None  # niveaux décochés par type
    order_mode: str | None = None  # « xp » ou « theme »
    margin_percent: int | None = Field(default=None, ge=0, le=90)  # % du temps imparti gardé en réserve avant d'accepter
    priority: list[str] | None = Field(default=None, max_length=100)  # ordre des types : le premier passe d'abord


class AllianceRequest(BaseModel):
    amount: str | int = "all"


class ErrantsRequest(BaseModel):
    time: str = Field(default="", max_length=5)


class OrderRequest(BaseModel):
    order: list[str] = Field(max_length=50)


class CredentialsRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)
    # None : garder le mot de passe déjà enregistré (le champ de la page reste vide, il n'est jamais réaffiché).
    password: Annotated[SecretStr, Field(min_length=1, max_length=256)] | None = None


class RecordingRequest(BaseModel):
    enabled: bool


class UniverseRequest(BaseModel):
    index: int = Field(ge=0, le=50)


class InstanceCreateRequest(BaseModel):
    universe: str = Field(min_length=1, max_length=MAX_UNIVERSE_LENGTH)
    name: str | None = Field(default=None, max_length=40)


class BasicAuthMiddleware:
    """Protège toute l'interface (HTTP et WebSocket) si UI_USER / UI_PASSWORD sont définis."""

    def __init__(self, app, user: str, password: str) -> None:
        self.app = app
        self._expected = (user, password)

    def _authorized(self, headers: dict[bytes, bytes]) -> bool:
        raw = headers.get(b"authorization", b"").decode("latin-1")
        scheme, _, token = raw.partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            user, _, password = base64.b64decode(token).decode("utf-8").partition(":")
        except (binascii.Error, UnicodeDecodeError):
            return False
        return secrets.compare_digest(user, self._expected[0]) & secrets.compare_digest(
            password, self._expected[1]
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and not self._authorized(dict(scope["headers"])):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            response = JSONResponse(
                {"detail": "Authentification requise."},
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="BoLeryos"'},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _same_origin(headers, host: str | None) -> bool:
    """Refuse les requêtes émises depuis un autre site (CSRF / détournement WebSocket)."""
    origin = headers.get("origin")
    return origin is None or urlsplit(origin).netloc == host


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    host = BrowserHost(settings)  # Chromium partagé : appartient à l'application, pas à une session de bot
    account = Account(settings.data_dir)  # identifiants et cookies du joueur, communs aux sessions de bot
    # Une instance de jeu = un bot sur un serveur, avec son dossier de données ; le compte reste à la racine de /data.
    # Les routes ci-dessous parlent à `bot`, un mandataire vers l'instance visée par la requête (voir instance_routing.py).
    manager = InstanceManager(settings, host, account)
    bot = BotProxy(manager)
    discord_store, discord = build_discord(settings.data_dir, manager)  # pilotage par Discord (réglages de l'application)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await manager.startup()
        await discord.apply()
        yield
        try:
            await discord.shutdown()
            await manager.shutdown()
        finally:
            await host.shutdown()

    app = FastAPI(title="BoLeryos", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.bot = bot
    app.state.host = host
    app.state.account = account
    app.state.manager = manager
    app.state.instance_id = manager.default_id

    @app.exception_handler(InstanceError)
    async def instance_error(_: Request, exc: InstanceError):
        return JSONResponse({"detail": exc.message}, status_code=exc.status, headers=NO_STORE)

    # --- API -----------------------------------------------------------------
    @app.post("/api/login")
    async def api_login(body: LoginRequest, request: Request):
        if not _same_origin(request.headers, request.headers.get("host")):
            raise HTTPException(403, "Origine refusée.")
        status = await bot.login(body.identifier, body.password.get_secret_value())
        return JSONResponse(status, headers=NO_STORE)

    @app.post("/api/logout")
    async def api_logout(request: Request):
        if not _same_origin(request.headers, request.headers.get("host")):
            raise HTTPException(403, "Origine refusée.")
        current = bot.target()
        status = await current.logout()
        await manager.logout_others(current)  # le compte est commun : les autres instances se déconnectent aussi
        return JSONResponse(status, headers=NO_STORE)

    # --- Instances de jeu (un bot par serveur) ------------------------------------
    @app.get("/api/instances")
    async def api_instances():
        return JSONResponse(manager.summary(), headers=NO_STORE)

    @app.post("/api/instances/scan")
    async def api_instances_scan(request: Request):
        """Lit la liste des serveurs du compte avec la session de connexion."""
        _check_origin(request)
        return JSONResponse(await manager.scan_universes(), headers=NO_STORE)

    @app.post("/api/instances")
    async def api_instances_create(body: InstanceCreateRequest, request: Request):
        _check_origin(request)
        manager.create(body.universe, body.name)
        return JSONResponse(manager.summary(), headers=NO_STORE)

    @app.post("/api/instances/{instance_id}/start")
    async def api_instances_start(instance_id: str, request: Request):
        _check_origin(request)
        await manager.start(instance_id)
        return JSONResponse(manager.summary(), headers=NO_STORE)

    @app.post("/api/instances/{instance_id}/stop")
    async def api_instances_stop(instance_id: str, request: Request):
        _check_origin(request)
        await manager.stop(instance_id)
        return JSONResponse(manager.summary(), headers=NO_STORE)

    @app.delete("/api/instances/{instance_id}")
    async def api_instances_delete(instance_id: str, request: Request):
        _check_origin(request)
        await manager.delete(instance_id)
        return JSONResponse(manager.summary(), headers=NO_STORE)

    # --- Exploration de la structure du site ------------------------------------
    def _check_origin(request: Request) -> None:
        if not _same_origin(request.headers, request.headers.get("host")):
            raise HTTPException(403, "Origine refusée.")

    install_discord(app, discord_store, discord, _check_origin)
    install_ruins(app, bot, _check_origin)
    install_foundry(app, bot, _check_origin)
    install_combat_recycle(app, bot, _check_origin)

    @app.post("/api/explore/recording")
    async def api_explore_recording(body: RecordingRequest, request: Request):
        _check_origin(request)
        bot.set_recording(body.enabled)
        return JSONResponse(bot.status(), headers=NO_STORE)

    @app.post("/api/explore/snapshot")
    async def api_explore_snapshot(request: Request):
        _check_origin(request)
        ok = await bot.snapshot_now()
        return JSONResponse({"ok": ok, **bot.status()}, headers=NO_STORE)

    @app.post("/api/explore/clear")
    async def api_explore_clear(request: Request):
        _check_origin(request)
        bot.clear_recording()
        return JSONResponse(bot.status(), headers=NO_STORE)

    @app.get("/api/actions/observed")
    async def api_actions_observed(writes: bool = True):
        """Actions envoyées par la page du jeu (forme et valeurs de jeu, jamais le jeton) : sert à écrire le moteur « api »."""
        return JSONResponse({"actions": bot.action_log.entries(only_writes=writes)}, headers=NO_STORE)

    @app.get("/api/explore/export")
    async def api_explore_export():
        data = await bot.export_structure()
        return JSONResponse(
            data,
            headers={**NO_STORE, "Content-Disposition": 'attachment; filename="boleryos-structure.json"'},
        )

    # --- Choix de l'univers -----------------------------------------------------
    @app.get("/api/universes")
    async def api_universes():
        return JSONResponse(await bot.list_universes(), headers=NO_STORE)

    @app.post("/api/universe")
    async def api_universe(body: UniverseRequest, request: Request):
        _check_origin(request)
        return JSONResponse(await bot.enter_universe(body.index), headers=NO_STORE)

    # --- Compte : identifiants gardés en mémoire seulement ----------------------------
    @app.get("/api/account")
    async def api_account():
        prefs = bot.supervisor.prefs.get()
        return JSONResponse(
            {
                "has_credentials": bot.has_credentials(),
                "hint": bot.credentials_hint(),  # jamais l'identifiant complet ni le mot de passe
                "universe": prefs["universe"],
                "universes": prefs["catalog"]["universes"],
                "saved_on_disk": bot.vault.available,  # le mot de passe survit à un redémarrage (chiffré)
                "ui_protected": settings.ui_user is not None,  # l'interface du bot demande un mot de passe
            },
            headers=NO_STORE,
        )

    @app.get("/api/account/form")
    async def api_account_form():
        """Pré-remplit les champs de la page : l'identifiant, jamais le mot de passe (seulement « il en existe un »)."""
        return JSONResponse(
            {"identifier": bot.credentials_identifier(), "has_password": bot.credentials_password_known()},
            headers=NO_STORE,
        )

    @app.post("/api/account/credentials")
    async def api_account_credentials(body: CredentialsRequest, request: Request):
        _check_origin(request)
        password = body.password.get_secret_value() if body.password else None
        if not bot.set_credentials(body.identifier.strip(), password):
            raise HTTPException(422, "Saisissez le mot de passe.")
        # Comme TBot : une fois les identifiants saisis, le bot se connecte et choisit l'univers tout seul.
        manager.credentials_changed(bot.target())  # les instances démarrées se reconnectent avec les nouveaux identifiants
        return JSONResponse({"has_credentials": True, "hint": bot.credentials_hint()}, headers=NO_STORE)

    @app.delete("/api/account/credentials")
    async def api_account_forget(request: Request):
        _check_origin(request)
        bot.forget_credentials()
        await manager.stop_keepers()  # le compte est commun : plus aucune instance ne se reconnecte seule
        return JSONResponse({"has_credentials": False, "hint": ""}, headers=NO_STORE)

    @app.post("/api/account/login")
    async def api_account_login(request: Request):
        """Relance tout de suite la connexion automatique (après une erreur ou une intervention manuelle)."""
        _check_origin(request)
        if not bot.has_credentials():
            bot.restore_credentials()  # identifiants enregistrés (après une déconnexion, par exemple)
        if not bot.has_credentials():
            raise HTTPException(409, "Aucun identifiant en mémoire : saisissez-les d'abord.")
        bot.supervisor.reset_connection()
        bot.supervisor.ensure_keeper()
        return JSONResponse({**bot.status(), "message": "Connexion relancée."}, headers=NO_STORE)

    # --- Scan des planètes ------------------------------------------------------------
    @app.get("/api/planets")
    async def api_planets():
        """Dernier scan des planètes (liste lue dans le jeu, date, origine, erreur éventuelle)."""
        return JSONResponse(bot.supervisor.scan_summary(), headers=NO_STORE)

    @app.post("/api/planets/scan")
    async def api_planets_scan(request: Request):
        """Relit tout de suite la liste des planètes dans le jeu (le bot doit être dans une partie)."""
        _check_origin(request)
        return JSONResponse(await bot.supervisor.scan_planets("manuel"), headers=NO_STORE)

    # --- Tableau de bord, événements, alertes -----------------------------------------
    @app.get("/api/events")
    async def api_events(after: float = 0.0, limit: int = 20):
        events = [e for e in bot.events(200) if e["t"] > after][-max(1, min(limit, 100)):]
        return JSONResponse(events, headers=NO_STORE)

    # --- Captures d'écran des erreurs (GRAZI-211) --------------------------------------
    @app.get("/api/captures")
    async def api_captures():
        """Images prises par le bot à chaque avertissement ou erreur dans le jeu (la plus récente d'abord)."""
        return JSONResponse({"captures": bot.captures.entries()}, headers=NO_STORE)

    @app.get("/api/captures/{name}")
    async def api_capture_image(name: str):
        path = bot.captures.path(name)
        if path is None:
            raise HTTPException(404, "Capture introuvable.")
        return FileResponse(path, media_type="image/jpeg", headers=NO_STORE)

    @app.delete("/api/captures")
    async def api_captures_clear(request: Request):
        _check_origin(request)
        return JSONResponse({"removed": bot.captures.clear()}, headers=NO_STORE)

    # --- Préférences (univers à rejoindre, délai de connexion) ---------------------------
    @app.get("/api/preferences")
    async def api_preferences():
        return JSONResponse(
            {"preferences": bot.supervisor.prefs.get(), "persistent": bot.supervisor.prefs.persistent}, headers=NO_STORE
        )

    @app.put("/api/preferences")
    async def api_preferences_put(body: PreferencesRequest, request: Request):
        _check_origin(request)
        previous_universe = bot.supervisor.prefs.get()["universe"]
        try:
            saved = bot.supervisor.prefs.update(body.model_dump(exclude_none=True))
        except PreferencesError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        if saved["universe"] != previous_universe:  # nouvel univers demandé : le bot réessaie tout de suite
            bot.supervisor.reset_connection()
        return JSONResponse(
            {"preferences": saved, "persistent": bot.supervisor.prefs.persistent}, headers=NO_STORE
        )

    # --- Fonctionnalités : interrupteur général, minuteurs, priorités ----------------------
    @app.get("/api/features")
    async def api_features():
        return JSONResponse(bot.scheduler.summary(), headers=NO_STORE)

    @app.put("/api/features/order")
    async def api_features_order(body: OrderRequest, request: Request):
        _check_origin(request)
        try:
            bot.scheduler.reorder(body.order)
        except FeaturesError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(bot.scheduler.summary(), headers=NO_STORE)

    @app.put("/api/features/{feature_id}")
    async def api_feature_update(feature_id: str, body: FeatureRequest, request: Request):
        _check_origin(request)
        try:
            bot.scheduler.update(feature_id, body.model_dump(exclude_none=True))
        except KeyError as exc:
            raise HTTPException(404, "Fonctionnalité inconnue.") from exc
        except FeaturesError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(bot.scheduler.summary(), headers=NO_STORE)

    @app.post("/api/bot/start")
    async def api_bot_start(request: Request):
        _check_origin(request)
        bot.scheduler.start()
        return JSONResponse(bot.scheduler.summary(), headers=NO_STORE)

    @app.post("/api/bot/stop")
    async def api_bot_stop(request: Request):
        _check_origin(request)
        bot.stop_with_missions()  # OFF, puis récompenses des missions du jour (1 fois par jour)
        return JSONResponse(bot.scheduler.summary(), headers=NO_STORE)

    @app.post("/api/bot/pause")
    async def api_bot_pause(body: PauseRequest, request: Request):
        """Bot sur OFF pendant `minutes`, puis de nouveau sur ON tout seul (annulée par un ordre ON ou OFF)."""
        _check_origin(request)
        try:
            bot.scheduler.pause.start(body.minutes)
        except PauseError as exc:
            raise HTTPException(409, str(exc)) from exc
        bot.log(f"Bot en pause {body.minutes} min (interface).", event=True)
        return JSONResponse(bot.scheduler.summary(), headers=NO_STORE)

    # --- Constructions : liste d'objectifs (bâtiment + niveau cible) et choix des planètes ----------
    def _known_planets() -> list[str]:
        return [p["name"] for p in bot.supervisor.scan_summary()["planets"]] or bot.supervisor.prefs.get()["catalog"]["planets"]

    install_probes(app, bot, _check_origin, _known_planets)
    install_devices(app, bot, _check_origin, _known_planets)
    install_points(app, bot, _check_origin)

    def _inventory() -> dict:
        return {**bot.inventory.get(), "reading": bot.inventory_reader.reading}

    def _research_inventory() -> dict:
        """Ce que l'onglet Recherches a besoin du relevé : niveaux de recherche, date, origine, erreur et relevé en cours."""
        data = _inventory()
        return {k: data[k] for k in ("researches", "read_at", "source", "error", "reading")}

    def _component_inventory() -> dict:
        """Effectif de chaque composant sur chaque planète : {"counts": {planète: {id: effectif}}, date, origine, erreur, relevé en cours}."""
        return {**bot.component_counts.get(), "reading": bot.producer.reading}

    def _population_inventory() -> dict:
        """Ce que l'onglet Population a besoin du relevé : effectif de chaque population sur chaque planète, date, origine, erreur."""
        data = _inventory()
        planets = [{"name": p["name"], "coords": p.get("coords", ""), "units": p.get("units", {})} for p in data["planets"]]
        return {"planets": planets, **{k: data[k] for k in ("read_at", "source", "error", "reading")}}

    def _roi() -> dict:
        """ROI du prochain niveau de chaque mine sur chaque planète : lignes calculées + date, erreur et relevé en cours."""
        saved = bot.roi.get()
        researches = bot.inventory.get()["researches"]
        return {"rows": build_rows(saved["planets"], researches), "read_at": saved["read_at"], "error": saved["error"], "reading": bot.roi_reader.reading}

    @app.get("/api/constructions")
    async def api_constructions():
        return JSONResponse(
            {
                "settings": bot.constructions.get(),
                "buildings": [{"id": b.id, "label": b.label, "page": b.page} for b in BUILDINGS],
                "planets": _known_planets(),
                "persistent": bot.constructions.persistent,
                "inventory": _inventory(),
                "roi": _roi(),
            },
            headers=NO_STORE,
        )

    @app.post("/api/constructions/roi/refresh")
    async def api_constructions_roi_refresh(request: Request):
        """Relit le coût du prochain niveau des trois mines sur chaque planète (page Industrie, lecture seule)."""
        _check_origin(request)
        await bot.roi_reader.refresh()
        return JSONResponse({"roi": _roi()}, headers=NO_STORE)

    @app.post("/api/constructions/inventory/refresh")
    async def api_constructions_inventory_refresh(request: Request):
        """Relit tout de suite l'inventaire de l'empire (Empire › Inventaire) : niveaux des bâtiments de chaque planète."""
        _check_origin(request)
        await bot.inventory_reader.refresh("manuel")
        return JSONResponse({"inventory": _inventory()}, headers=NO_STORE)

    @app.put("/api/constructions")
    async def api_constructions_put(body: ConstructionsRequest, request: Request):
        _check_origin(request)
        def with_inventory() -> list[str]:  # le tableau propose les planètes de l'inventaire, même si le scan est vide ou en retard
            current = bot.constructions.get()
            saved = [ln["planet"] for ln in current["queue"] if ln.get("planet")] + [p for p in current.get("modes", {}) if p]  # une ligne ou un mode déjà enregistré ne bloque pas l'enregistrement suivant
            return list(dict.fromkeys(_known_planets() + [p["name"] for p in bot.inventory.get()["planets"]] + saved))

        try:
            saved = bot.constructions.replace(body.model_dump(), with_inventory)
        except ConstructionError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse({"settings": saved}, headers=NO_STORE)

    # --- Constructions : option « transporter les ressources manquantes » -------------------------------------
    def _transport_payload() -> dict:
        return {
            "settings": bot.transports.get(),
            "planets": _known_planets(),
            "ships": bot.transport_ships.get(),
            "scanning": bot.transporter.scanning,
            "methods": METHODS,
            "margin_step": TRANSPORT_MARGIN_STEP,
            "margin_max": TRANSPORT_MAX_MARGIN,
            "persistent": bot.transports.persistent,
        }

    @app.get("/api/transport")
    async def api_transport():
        return JSONResponse(_transport_payload(), headers=NO_STORE)

    @app.put("/api/transport")
    async def api_transport_put(body: TransportRequest, request: Request):
        _check_origin(request)
        try:
            bot.transports.replace(body.model_dump(), _known_planets, bot.transport_ships.known_names)
        except TransportError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        bot.transporter._unconfirmed = 0  # le joueur a revu l'option : on repart de zéro
        return JSONResponse(_transport_payload(), headers=NO_STORE)

    @app.post("/api/transport/scan")
    async def api_transport_scan(request: Request, body: TransportScanRequest | None = None):
        """Relève les vaisseaux (et leur soute) de chaque planète donneuse cochée. Lecture seule, rien n'est lancé."""
        _check_origin(request)
        asked = body.planets if body and body.planets is not None else bot.transports.get()["donors"]
        known = _known_planets()
        planets = [p for p in dict.fromkeys(asked) if p in known]  # seulement des planètes connues du scan
        result = await bot.transporter.scan_ships(planets, "manuel")
        return JSONResponse({**_transport_payload(), "error": result["error"]}, headers=NO_STORE)

    # --- Recherches : liste d'objectifs (recherche + niveau cible) et planète chargée des recherches ----------
    @app.get("/api/researches")
    async def api_researches():
        return JSONResponse(
            {
                "settings": bot.researches.get(),
                "researches": [{"id": r.id, "label": r.label, "tab": r.tab} for r in RESEARCHES],
                "planets": _known_planets(),
                "persistent": bot.researches.persistent,
                "inventory": _research_inventory(),
            },
            headers=NO_STORE,
        )

    @app.put("/api/researches")
    async def api_researches_put(body: ResearchesRequest, request: Request):
        _check_origin(request)
        try:
            saved = bot.researches.replace(body.model_dump(), _known_planets)
        except ResearchError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse({"settings": saved}, headers=NO_STORE)

    # --- Population : lignes de recrutement (population, mode, quantité, planète) ----------
    @app.get("/api/populations")
    async def api_populations():
        return JSONResponse(
            {
                "settings": bot.populations.get(),
                "populations": [{"id": p.id, "label": p.label, "tab": p.tab} for p in POPULATIONS],
                "planets": _known_planets(),
                "persistent": bot.populations.persistent,
                "inventory": _population_inventory(),
            },
            headers=NO_STORE,
        )

    @app.put("/api/populations")
    async def api_populations_put(body: PopulationsRequest, request: Request):
        _check_origin(request)
        def with_inventory() -> list[str]:  # le tableau propose les planètes de l'inventaire, même si le scan est vide ou en retard
            saved = [p for ln in bot.populations.get()["queue"] for p in ln["planets"]]  # une ligne déjà enregistrée ne bloque pas l'enregistrement suivant
            return list(dict.fromkeys(_known_planets() + [p["name"] for p in bot.inventory.get()["planets"]] + saved))

        try:
            saved = bot.populations.replace(body.model_dump(), with_inventory)
        except PopulationError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse({"settings": saved}, headers=NO_STORE)

    # --- Chantier spatial : scan des modèles, Assemblages (vaisseaux) et Composants ---------------
    @app.get("/api/models")
    async def api_models():
        """Dernier scan des modèles de vaisseaux (liste lue dans l'onglet Assemblages, date, origine, erreur éventuelle)."""
        return JSONResponse({**bot.supervisor.models_summary(), "known": bot.supervisor.known_models()}, headers=NO_STORE)

    @app.post("/api/models/scan")
    async def api_models_scan(request: Request):
        """Relit tout de suite les modèles dans le jeu (le bot doit être dans une partie)."""
        _check_origin(request)
        return JSONResponse({**await bot.supervisor.scan_models("manuel"), "known": bot.supervisor.known_models()}, headers=NO_STORE)

    @app.get("/api/ships")
    async def api_ships():
        return JSONResponse(
            {
                "settings": bot.ships.get(),
                "models": bot.supervisor.known_models(),
                "planets": _known_planets(),
                "persistent": bot.ships.persistent,
            },
            headers=NO_STORE,
        )

    @app.put("/api/ships")
    async def api_ships_put(body: QuantityRequest, request: Request):
        _check_origin(request)
        try:
            saved = bot.ships.replace(body.model_dump(), _known_planets, bot.supervisor.known_models)
        except LineError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse({"settings": saved}, headers=NO_STORE)

    @app.get("/api/components")
    async def api_components():
        return JSONResponse(
            {
                "settings": bot.components.get(),
                "components": [{"id": c.id, "label": c.label, "category": c.category} for c in COMPONENTS],
                "planets": _known_planets(),
                "persistent": bot.components.persistent,
                "inventory": _component_inventory(),
            },
            headers=NO_STORE,
        )

    @app.post("/api/components/inventory/refresh")
    async def api_components_inventory_refresh(request: Request):
        """Relit tout de suite les effectifs de composants de chaque planète (onglet Composants du Chantier spatial, lecture seule)."""
        _check_origin(request)
        await bot.producer.survey("manuel")
        return JSONResponse({"inventory": _component_inventory()}, headers=NO_STORE)

    @app.put("/api/components")
    async def api_components_put(body: QuantityRequest, request: Request):
        _check_origin(request)

        def known() -> list[str]:  # une ligne déjà enregistrée (planète disparue du scan) ne bloque pas l'enregistrement suivant
            saved = [p for ln in bot.components.get()["queue"] for p in ln["planets"]]
            return list(dict.fromkeys(_known_planets() + saved))

        try:
            saved = bot.components.replace(body.model_dump(), known)
        except LineError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse({"settings": saved}, headers=NO_STORE)

    # --- Exploration : réglages, relevé du jour (brèches les plus proches, modèles du jeu) -----------
    def _explorations_payload() -> dict:
        return {
            "settings": bot.explorations.get(),
            "daily": bot.explorations.daily(),
            "planets": _known_planets(),
            "units": {"PILLARS": list(PILLAR_UNITS), "FLEET": bot.supervisor.known_models()},
            "models": bot.explorations.known_models(),
            "methods": METHODS,
            "scanning": bot.explorer.scanning,
            "persistent": bot.explorations.persistent,
        }

    @app.get("/api/explorations")
    async def api_explorations():
        return JSONResponse(_explorations_payload(), headers=NO_STORE)

    @app.put("/api/explorations")
    async def api_explorations_put(body: ExplorationRequest, request: Request):
        _check_origin(request)
        try:
            bot.explorations.replace(body.model_dump(), _known_planets())
        except ExplorationError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_explorations_payload(), headers=NO_STORE)

    @app.post("/api/explorations/scan")
    async def api_explorations_scan(request: Request):
        """Refait tout de suite le relevé du jour : brèche la plus proche de chaque planète visée et modèles du jeu."""
        _check_origin(request)
        await bot.explorer.scan("manuel")
        return JSONResponse(_explorations_payload(), headers=NO_STORE)

    # --- Fouilles : lignes, délai avant relance, relevé du jour (sites libres), Fouilles suivies -----------
    def _excavations_payload() -> dict:
        return {
            "settings": bot.excavations.get(),
            "daily": bot.excavations.daily(),
            "tracked": bot.excavations.tracked(),
            "mira_cut": bot.excavations.mira_cut(),
            "event": bot.excavations.event(),
            "planets": _known_planets(),
            "units": list(EXCAVATION_UNITS),
            "durations": list(EXCAVATION_DURATIONS),
            "max_team": EXCAVATION_MAX_TEAM,
            "scanning": bot.excavator.scanning,
            "persistent": bot.excavations.persistent,
        }

    @app.get("/api/excavations")
    async def api_excavations():
        return JSONResponse(_excavations_payload(), headers=NO_STORE)

    @app.put("/api/excavations")
    async def api_excavations_put(body: ExcavationRequest, request: Request):
        _check_origin(request)
        data = body.model_dump()
        current = bot.excavations.get()
        for key in ("event_auto", "event_pre", "event_margin_min"):  # réglés dans l'onglet de l'évènement : inchangés ici
            if data[key] is None:
                data[key] = current.get(key, EXCAVATION_DEFAULTS[key])
        data["event_schedule"] = current.get("event_schedule", EXCAVATION_DEFAULTS["event_schedule"])
        try:
            bot.excavations.replace(data, _known_planets())
        except ExcavationError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_excavations_payload(), headers=NO_STORE)

    # --- Évènement de Fouilles « Appel des profondeurs » (GRAZI-289) : une case, le nom lu dans le jeu -----------
    def _excavation_event_payload() -> dict:
        s = bot.excavations.get()
        return {"enabled": s.get("event_auto", True), "pre": s.get("event_pre", True), "margin_min": s.get("event_margin_min", 60),
                "schedule": s.get("event_schedule"), "global_planning": bot.planning.get(),
                "event": bot.excavations.event(), "seen": bot.excavator.seen, "searching": bot.excavator.searching,
                "plan": _excavation_plan(s)}

    def _excavation_plan(s: dict) -> dict | None:
        """Plan prévu de l'évènement suivi (voir excavation_plan), recalculé à chaque lecture de l'onglet. None : rien à prévoir."""
        event = bot.excavations.event()
        if not event or not event.get("id") or not s.get("event_auto", True):
            return None
        now = time.time()
        wanted = len(excavation_slots(s, _known_planets()))
        cap = bot.excavations.daily().get("max_active") or wanted
        running = [t for t in bot.excavations.tracked() if t.get("end", 0) > now]
        plan = None if bot.scheduler.store.ignores_planning("excavations") else bot.planning.get()
        own = s.get("event_schedule") or {}
        out = simulate_excavation_plan(event, running, min(wanted, cap), bool(s.get("mira")), bot.excavations.mira_cut(),
                                       (s.get("delay_min") or 0) * 60, s.get("event_margin_min", 60) * 60, s.get("event_pre", True),
                                       plan, now, s.get("duration", 3), bool(s.get("long_sleep")),
                                       own if own.get("enabled") else None)
        return {**out, "now": now}

    @app.get("/api/excavations/event")
    async def api_excavation_event():
        return JSONResponse(_excavation_event_payload(), headers=NO_STORE)

    @app.put("/api/excavations/event")
    async def api_excavation_event_put(body: ExcavationEventRequest, request: Request):
        _check_origin(request)
        patch = {"event_auto": body.enabled, "event_pre": body.pre, "event_margin_min": body.margin_min, "event_schedule": body.schedule}
        try:
            bot.excavations.set_event_settings({k: v for k, v in patch.items() if v is not None})
        except ExcavationError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_excavation_event_payload(), headers=NO_STORE)

    @app.post("/api/excavations/event/search")
    async def api_excavation_event_search(request: Request):
        """Bouton « Rechercher l'évènement » : le bot ouvre la page Missions et retient le prochain évènement de Fouilles."""
        _check_origin(request)
        await bot.excavator.search_event()
        return JSONResponse(_excavation_event_payload(), headers=NO_STORE)

    @app.post("/api/excavations/scan")
    async def api_excavations_scan(request: Request):
        """Refait tout de suite le relevé du jour : sites libres les plus proches de chaque planète de départ."""
        _check_origin(request)
        await bot.excavator.scan("manuel")
        return JSONResponse(_excavations_payload(), headers=NO_STORE)

    # --- Piratage : planète de départ, délai avant relance, Errants les plus proches, suivi de Naël -----------
    def _hackings_payload() -> dict:
        return {"settings": bot.hackings.get(), "daily": bot.hackings.daily(), "state": bot.hackings.state(),
                "planets": _known_planets(), "scanning": bot.hacker.scanning, "persistent": bot.hackings.persistent}

    @app.get("/api/hackings")
    async def api_hackings():
        return JSONResponse(_hackings_payload(), headers=NO_STORE)

    @app.put("/api/hackings")
    async def api_hackings_put(body: HackingRequest, request: Request):
        _check_origin(request)
        try:
            bot.hackings.replace(body.model_dump(), _known_planets())
        except HackingError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_hackings_payload(), headers=NO_STORE)

    @app.post("/api/hackings/scan")
    async def api_hackings_scan(request: Request):
        """Refait tout de suite le relevé : Errants les plus proches de la planète de départ, dans le ratio ×2."""
        _check_origin(request)
        if bot.hackings.get()["planet"]:
            await bot.hacker.scan("manuel")
        return JSONResponse(_hackings_payload(), headers=NO_STORE)

    # --- Places de mission : places gardées libres et priorités entre Fouilles, Explorations, Forages, Piratage -----------
    def _slots_payload() -> dict:
        order = bot.slots.get()["order"]
        needs = {f: slot_need(bot, f) for f in order}
        enabled = {f: bot.scheduler.store.get(f)["enabled"] for f in order}
        return {"settings": bot.slots.get(), "seen": bot.slots.seen(), "labels": SLOT_LABELS, "needs": needs, "enabled": enabled,
                "persistent": bot.slots.persistent}

    @app.get("/api/slots")
    async def api_slots():
        return JSONResponse(_slots_payload(), headers=NO_STORE)

    @app.put("/api/slots")
    async def api_slots_put(body: SlotsRequest, request: Request):
        _check_origin(request)
        try:
            bot.slots.replace(body.model_dump())
        except SlotError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_slots_payload(), headers=NO_STORE)

    # --- Piliers programmés : ouverture / fermeture à une date et une heure précises -----------
    def _pillars_payload(error: str = "") -> dict:
        store = bot.pillars
        problems = store.problems()
        changes = [{**c, "click_at": pillar_click_time(c), "problem": problems.get(c["id"], "")} for c in store.changes()]
        return {"changes": changes, "status": store.status(), "planets": _known_planets(), "scanning": bot.pillar.scanning,
                "persistent": store.persistent, "error": error, "rules": {"effect_minutes": 60, "between_hours": 24, "max_closed": 2}}

    @app.get("/api/pillars")
    async def api_pillars():
        return JSONResponse(_pillars_payload(), headers=NO_STORE)

    @app.post("/api/pillars/changes")
    async def api_pillars_add(body: PillarChangeRequest, request: Request):
        """Programme un changement ; refusé (422, raison en français) si le jeu ne pourra pas le faire."""
        _check_origin(request)
        try:
            change = bot.pillars.add(body.planet, body.action, body.at, _known_planets())
        except PillarError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        bot.log(f"Piliers : {PILLAR_ACTIONS[change['action']].lower()} {change['planet']} programmé, effectif le {pillar_when(change['at'])}.", event=True, feature="pillars")
        return JSONResponse(_pillars_payload(), headers=NO_STORE)

    @app.delete("/api/pillars/changes/{change_id}")
    async def api_pillars_remove(change_id: str, request: Request):
        _check_origin(request)
        if not bot.pillars.remove(change_id):
            raise HTTPException(404, detail=["Changement introuvable."])
        return JSONResponse(_pillars_payload(), headers=NO_STORE)

    @app.post("/api/pillars/scan")
    async def api_pillars_scan(request: Request):
        """Relève tout de suite l'état des Piliers de chaque planète (fenêtre « Gérer les Piliers »)."""
        _check_origin(request)
        result = await bot.pillar.scan("manuel")
        return JSONResponse(_pillars_payload(result.get("error", "")), headers=NO_STORE)

    # --- Retours de flottes : flottes en vol (Capteurs) et heure de retour voulue -----------
    def _fleets_payload(error: str = "") -> dict:
        store = bot.fleets
        snap = store.snapshot()
        fleets = [f for f in snap["fleets"] if not f["excluded"]]
        return {"fleets": fleets, "excluded": len(snap["fleets"]) - len(fleets), "read_at": snap["read_at"], "recalls": store.recalls(),
                "margin": store.margin(), "scanning": bot.fleet.scanning, "persistent": store.persistent, "error": error}

    @app.get("/api/fleets")
    async def api_fleets():
        return JSONResponse(_fleets_payload(), headers=NO_STORE)

    @app.post("/api/fleets/scan")
    async def api_fleets_scan(request: Request):
        """Relève tout de suite les flottes en vol (panneau Capteurs, lecture seule)."""
        _check_origin(request)
        result = await bot.fleet.scan("manuel")
        return JSONResponse(_fleets_payload(result.get("error", "")), headers=NO_STORE)

    @app.post("/api/fleets/recalls")
    async def api_fleets_add(body: FleetRecallRequest, request: Request):
        _check_origin(request)
        try:
            recall = bot.fleets.add(body.fleet_id, body.at)
        except FleetError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        bot.log(f"Flottes : retour de {recall['fleet']['label']} programmé pour le {fleet_when(recall['at'])}.", event=True, feature="fleets")
        bot.scheduler.wake("fleets")  # sans attendre le prochain passage (jusqu'à 30 min) : le retour est pris en compte tout de suite
        return JSONResponse(_fleets_payload(), headers=NO_STORE)

    @app.delete("/api/fleets/recalls/{recall_id}")
    async def api_fleets_remove(recall_id: str, request: Request):
        _check_origin(request)
        if not bot.fleets.remove(recall_id):
            raise HTTPException(404, detail=["Retour introuvable."])
        return JSONResponse(_fleets_payload(), headers=NO_STORE)

    @app.put("/api/fleets/settings")
    async def api_fleets_settings(body: FleetSettingsRequest, request: Request):
        _check_origin(request)
        try:
            bot.fleets.set_margin(body.margin)
        except FleetError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_fleets_payload(), headers=NO_STORE)

    # --- Planning : plages horaires actives par jour (heure française) -----------
    def _planning_payload() -> dict:
        settings = bot.planning.get()
        st = planning_state(settings)
        if not settings["enabled"]:
            message = "Planning désactivé : le bot agit à toute heure quand il est sur ON."
        elif st["active"]:
            message = f"Dans une plage active jusqu'à {planning_describe(st['until'])}."
        else:
            message = f"Hors plage : reprise {planning_describe(st['next'])}." if st["next"] else "Hors plage : aucune plage prévue."
        return {"settings": settings, "active": st["active"], "message": message, "days": PLANNING_DAY_LABELS,
                "persistent": bot.planning.persistent}

    @app.get("/api/planning")
    async def api_planning():
        return JSONResponse(_planning_payload(), headers=NO_STORE)

    @app.put("/api/planning")
    async def api_planning_put(body: PlanningRequest, request: Request):
        _check_origin(request)
        try:
            bot.planning.replace(body.model_dump())
        except PlanningError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        bot.log("Planning enregistré.", event=True)
        return JSONResponse(_planning_payload(), headers=NO_STORE)

    # --- Horaires propres au Piratage et à l'Exploration (dans le planning du bot) -----------
    def _feature_hours_payload(fid: str) -> dict:
        if fid not in FEATURE_HOURS:
            raise HTTPException(404, detail=["Fonctionnalité sans horaires propres."])
        return {"settings": bot.feature_hours.get(fid), "message": bot.feature_hours.message(fid), "days": PLANNING_DAY_LABELS,
                "global": bot.planning.get(), "persistent": bot.feature_hours.persistent}

    @app.get("/api/feature-hours/{fid}")
    async def api_feature_hours(fid: str):
        return JSONResponse(_feature_hours_payload(fid), headers=NO_STORE)

    @app.put("/api/feature-hours/{fid}")
    async def api_feature_hours_put(fid: str, body: PlanningRequest, request: Request):
        _check_origin(request)
        if fid not in FEATURE_HOURS:
            raise HTTPException(404, detail=["Fonctionnalité sans horaires propres."])
        try:
            # Une fonctionnalité qui ignore le planning général peut avoir des plages hors de celui-ci.
            general = {} if bot.scheduler.store.get(fid)["ignore_planning"] else bot.planning.get()
            bot.feature_hours.replace(fid, body.model_dump(), general)
        except FeatureHoursError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        bot.log(f"Horaires du {FEATURE_HOURS[fid]} enregistrés.", event=True, feature=fid)
        return JSONResponse(_feature_hours_payload(fid), headers=NO_STORE)

    # --- Forages de planètes minières : réglages et forages suivis -----------
    def _minings_payload() -> dict:
        return {"settings": bot.minings.get(), "tracked": bot.minings.tracked(), "planets": _known_planets(),
                "resources": MINING_RESOURCES, "drills": MINING_DRILLS, "max_miners": MINING_MAX_MINERS, "persistent": bot.minings.persistent}

    @app.get("/api/minings")
    async def api_minings():
        return JSONResponse(_minings_payload(), headers=NO_STORE)

    @app.put("/api/minings")
    async def api_minings_put(body: MiningRequest, request: Request):
        _check_origin(request)
        try:
            bot.minings.replace(body.model_dump(), _known_planets())
        except MiningError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_minings_payload(), headers=NO_STORE)

    # --- Alliance : nombre de jetons donnés à chaque passage à la technologie prioritaire -----------
    @app.get("/api/alliance")
    async def api_alliance():
        return JSONResponse({"settings": bot.alliance.get(), "persistent": bot.alliance.persistent}, headers=NO_STORE)

    @app.put("/api/alliance")
    async def api_alliance_put(body: AllianceRequest, request: Request):
        _check_origin(request)
        try:
            saved = bot.alliance.replace(body.model_dump())
        except AllianceError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse({"settings": saved, "persistent": bot.alliance.persistent}, headers=NO_STORE)

    # --- Quêtes quotidiennes : tous les types de quêtes du jeu, et les cases « accepter » / « actualiser » -----------
    def _quests_payload() -> dict:
        labels = {f.id: f.label for f in FEATURES}
        types = [{"key": t.key, "title": t.title, "category": t.category, "method": t.exploration_method, "nature": nature_of(t.key), "never_accepted": t.key in NEVER_ACCEPTED, "random_gain": t.key in EXPLORATION_GAINS,
                  "features": [{"id": f, "label": labels.get(f, f)} for f in t.features]} for t in QUEST_TYPES]
        store = bot.quest_settings
        levels = [{"name": n, "xp": xp, "echos": e, "hours": h} for n, xp, e, h in LEVELS]
        # Relevés de toutes les instances réunis (même catalogue de quêtes), y compris celles qui sont arrêtées (lus sur le disque).
        seen = merge_seen(all_surveys(settings.data_dir, bot.quest_seen.get()))
        return {"types": types, "levels": levels, "seen": seen, "declared": declared_view(seen), "settings": store.get(),
                "customized": store.customized, "persistent": store.persistent, "plans": bot.quest_plans.get(),
                "points": bot.quest_points.get(),
                "preview": quest_preview(bot.quest_seen.last_cards, set(store.get()["accept"]), set(store.get()["reroll"]), store.get()["priority"],
                                         store.get()["levels_off"], store.get()["order_mode"]),
                "write_error": bot.quest_seen.write_error or bot.quest_scan_day.write_error}

    @app.post("/api/quests/scan")
    async def api_quests_scan(request: Request):
        """Relevé des cartes de quêtes affichées par le jeu (lecture seule : aucun bouton d'action n'est cliqué). Possible hors
        planning : le jeu est rouvert le temps du relevé (jusqu'à 5 minutes d'attente), puis refermé par le planning."""
        _check_origin(request)
        try:
            result = await bot.quest_pass.scan_now()
        except QuestScanRefused as exc:
            raise HTTPException(409, detail=f"Relevé impossible maintenant : {exc}.") from exc
        return JSONResponse({"result": result, **_quests_payload()}, headers=NO_STORE)

    @app.post("/api/quests/simulate")
    async def api_quests_simulate(request: Request):
        """Simulation des dons d'alliance sur le jeu réel : lit les cartes et les jetons, dit ce que le bot déciderait ; aucun clic d'action."""
        _check_origin(request)
        try:
            return JSONResponse(await bot.quest_pass.simulate_now(), headers=NO_STORE)
        except QuestScanRefused as exc:
            raise HTTPException(409, detail=f"Simulation impossible maintenant : {exc}.") from exc

    @app.get("/api/quests")
    async def api_quests():
        return JSONResponse(_quests_payload(), headers=NO_STORE)

    @app.put("/api/quests")
    async def api_quests_put(body: QuestSettingsRequest, request: Request):
        _check_origin(request)
        try:
            current = bot.quest_settings.get()  # les champs non envoyés gardent leur valeur
            bot.quest_settings.replace({**current, **{k: v for k, v in body.model_dump().items() if v is not None}})
        except QuestSettingsError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_quests_payload(), headers=NO_STORE)

    # --- Scan des Errants : classement par points et positions, à la demande ou une fois par jour -----------
    def _errants_payload() -> dict:
        return {"settings": bot.errants.settings(), "status": bot.errant_scan.status(), "result": bot.errants.result(),
                "next_auto": bot.errants.next_auto(), "factions": SPY_FACTIONS, "persistent": bot.errants.persistent,
                "groups": bot.errants.groups(bot.supervisor.scanned_planets)}

    @app.get("/api/errants")
    async def api_errants():
        return JSONResponse(_errants_payload(), headers=NO_STORE)

    @app.put("/api/errants")
    async def api_errants_put(body: ErrantsRequest, request: Request):
        _check_origin(request)
        try:
            bot.errants.replace_settings(body.model_dump())
        except ErrantError as exc:
            raise HTTPException(422, detail=exc.errors) from exc
        return JSONResponse(_errants_payload(), headers=NO_STORE)

    @app.post("/api/errants/start")
    async def api_errants_start(request: Request):
        """Lance le scan maintenant (il prend la place d'un passage ; le bot n'est pas mis sur OFF)."""
        _check_origin(request)
        refused = bot.errant_scan.start()
        if refused:
            raise HTTPException(409, detail=refused)
        return JSONResponse(_errants_payload(), headers=NO_STORE)

    @app.post("/api/errants/stop")
    async def api_errants_stop(request: Request):
        _check_origin(request)
        bot.errant_scan.stop()
        return JSONResponse(_errants_payload(), headers=NO_STORE)

    @app.get("/api/status")
    async def api_status(limit: int = 50):
        return JSONResponse({**bot.status(), "logs": bot.logs(max(1, min(limit, 1000)))}, headers=NO_STORE)

    @app.get("/api/display")
    async def api_display():
        """« vnc » : navigateur complet (vraie fenêtre Chromium affichée par noVNC) ; « images » : vue par images."""
        d = bot.display
        return JSONResponse({"mode": "vnc" if d is not None and NOVNC_DIR.is_dir() else "images",
                             "width": d.width if d else None, "height": d.height if d else None}, headers=NO_STORE)

    @app.websocket("/ws/vnc")
    async def ws_vnc(ws: WebSocket):
        """Relais WebSocket ↔ serveur VNC local (127.0.0.1) : aucun port VNC n'est exposé hors du conteneur."""
        try:
            session = bot.target()  # l'instance visée est fixée une fois pour toute la connexion
        except InstanceError:
            await ws.close(code=1008)
            return
        if not _same_origin(ws.headers, ws.headers.get("host")) or session.display is None:
            await ws.close(code=1008)
            return
        protocols = ws.scope.get("subprotocols") or []
        await ws.accept(subprotocol="binary" if "binary" in protocols else None)
        session.viewer_joined()
        session.start_in_background()
        writer = None
        try:
            await session.display.ensure()
            reader, writer = await asyncio.open_connection("127.0.0.1", session.display.port)

            async def upstream() -> None:  # clavier, souris, presse-papiers de l'utilisateur → VNC
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        return
                    data = msg.get("bytes") if msg.get("bytes") is not None else (msg.get("text") or "").encode()
                    writer.write(data)
                    await writer.drain()

            async def downstream() -> None:  # images de l'écran → navigateur de l'utilisateur
                while True:
                    data = await reader.read(65536)
                    if not data:
                        return
                    await ws.send_bytes(data)

            tasks = [asyncio.create_task(upstream()), asyncio.create_task(downstream())]
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, RuntimeError, WebSocketDisconnect):
            pass
        finally:
            if writer is not None:
                writer.close()
            session.viewer_left()
            try:
                await ws.close()
            except (RuntimeError, WebSocketDisconnect):
                pass  # déjà fermé par le navigateur

    @app.websocket("/ws/vision")
    async def ws_vision(ws: WebSocket):
        if not _same_origin(ws.headers, ws.headers.get("host")):
            await ws.close(code=1008)
            return
        try:
            session = bot.target()  # l'instance visée est fixée une fois pour toute la connexion
        except InstanceError:
            await ws.close(code=1008)
            return
        await ws.accept()
        session.viewer_joined()
        session.start_in_background()  # le navigateur affiche le site même sans connexion

        async def reader() -> None:
            """Reçoit les ordres de l'interface (contrôle manuel, taille d'affichage, souris, clavier)."""
            while True:
                raw = await ws.receive_text()
                if len(raw) > 4000:
                    continue
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    await session.handle_input(msg)

        reader_task = asyncio.create_task(reader())
        last_frame = -1
        last_status = None
        last_status_time = 0.0
        try:
            while not reader_task.done():  # la tâche se termine quand le client part
                frame_id, image = session.frame()
                if image is not None and frame_id != last_frame:
                    await ws.send_bytes(image)  # image JPEG brute, sans conversion en texte
                    last_frame = frame_id
                    await asyncio.sleep(MIN_FRAME_INTERVAL)  # plafonne le débit (~25 images/s)
                status = {**session.status(), "logs": session.logs()}
                now = time.monotonic()
                if status != last_status or now - last_status_time > 2:
                    await ws.send_json(status)
                    last_status, last_status_time = status, now
                await session.wait_frame(WS_TICK)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            reader_task.cancel()
            await asyncio.gather(reader_task, return_exceptions=True)
            session.viewer_left()

    # --- Pages ---------------------------------------------------------------
    def page(name: str):
        async def handler():
            return FileResponse(STATIC_DIR / name, headers=NO_STORE)

        return handler

    app.add_api_route("/", page("home.html"), methods=["GET"], include_in_schema=False)
    app.add_api_route("/ecran", page("ecran.html"), methods=["GET"], include_in_schema=False)
    app.add_api_route("/reglages", page("reglages.html"), methods=["GET"], include_in_schema=False)
    app.add_api_route("/suivi", page("suivi.html"), methods=["GET"], include_in_schema=False)

    def redirect(target: str):
        async def handler():
            return RedirectResponse(target)

        return handler

    # Anciennes adresses : les favoris continuent de fonctionner.
    app.add_api_route("/vision", redirect("/ecran"), methods=["GET"], include_in_schema=False)
    app.add_api_route("/actions", redirect("/reglages"), methods=["GET"], include_in_schema=False)
    app.add_api_route("/fonctionnalites", redirect("/reglages#features"), methods=["GET"], include_in_schema=False)
    app.mount("/static", NoStoreStaticFiles(directory=STATIC_DIR), name="static")
    if NOVNC_DIR.is_dir():  # client noVNC (paquet « novnc » de l'image Docker)
        app.mount("/novnc", NoStoreStaticFiles(directory=NOVNC_DIR), name="novnc")

    app.add_middleware(InstanceScopeMiddleware)  # `/api/i/<instance>/…` → `/api/…` pour l'instance nommée
    if settings.ui_user and settings.ui_password:
        app.add_middleware(BasicAuthMiddleware, user=settings.ui_user, password=settings.ui_password)
    return app


app = create_app()

"""Moteur « api » : lit l'état du jeu par les appels directs du client (`POST /join`), sans lire les pages.

Il ne se connecte pas : la connexion reste humaine (Cloudflare Turnstile). Il reprend les en-têtes d'authentification que le
navigateur de la session envoie déjà à l'API de l'univers (jeton, contrat client). Rien de tout cela n'est écrit dans un
journal, un fichier ou une réponse de l'interface.

**Lecture seule, par choix** : le serveur du jeu refuse (HTTP 403, Cloudflare, `request_forbidden`) la connexion WebSocket
d'un client qui n'est pas le navigateur du jeu (relevé du 2026-11-21) ; les actions passent donc par Chromium, que le moteur
« hybride » (engine.py) combine avec cette lecture. Ce refus n'est pas contourné : c'est la protection qu'on cherche à observer.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

import httpx

from .economy_state import (
    QUEUE_FIELDS, Production, checked_planets, integer, model_names, production, queue_ends, queue_lines, research_levels,
)
from .planets import GameUiError, PlanetInfo

API_HOST_RE = re.compile(r"^https://([a-z0-9-]+)-api\.aleryos\.com$")
FORWARDED_HEADERS = ("authorization", "x-aleryos-client-contract", "origin", "referer", "user-agent")
STATE_CACHE_SECONDS = 3.0  # plusieurs lectures de suite (planètes, modèles, inventaire) partagent le même état
TIMEOUT_SECONDS = 20.0

# Bâtiments et populations : nom de la clé dans l'état du jeu → identifiant du bot (voir constructions.py et populations.py).
BUILDING_IDS = {
    "mineFer": "mine-de-fer", "extracteurCristal": "extracteur-de-cristal", "synthetiseurEther": "synthetiseur-d-ether",
    "centraleEnergetique": "centrale-energetique", "centraleImpulsion": "centrale-a-impulsion", "hangarFer": "hangar-de-fer",
    "hangarCristal": "hangar-de-cristal", "cuveEther": "cuve-d-ether", "usineRobot": "usine-robot",
    "chantierSpatial": "chantier-spatial", "centreRecherche": "centre-de-recherche", "caserne": "caserne",
    "institutFormation": "institut-de-formation", "matriceCoalescence": "matrice-de-coalescence",
    "resonanceTower": "tour-a-resonance", "terraformeur": "terraformeur",
}
UNIT_IDS = {
    "rempart": "rempart-de-fer", "spectre": "spectre-du-rift", "surchargeur": "surchargeur-plasmique",
    "faucheur": "faucheur-cinetique", "pilote": "pilote", "technicien": "technicien", "informaticien": "informaticien",
    "scientifique": "scientifique", "ingenieur": "ingenieur", "mineur": "mineur",
}


def universe_of(base_url: str) -> str:
    match = API_HOST_RE.match(base_url)
    return match.group(1) if match else ""


def _page_universe(url: str) -> str:
    match = re.match(r"^/game/([a-z0-9-]+)/", urlsplit(url).path)
    return match.group(1) if match else ""


def planet_infos(state: dict) -> list[PlanetInfo]:
    """Planètes du joueur : nom, coordonnées (adresse spatiale), stocks de Fer, Cristal, Éther."""
    out = []
    for planet in checked_planets(state):
        res = planet.get("resources")
        if not isinstance(res, dict):
            raise GameUiError("ressources de la planète absentes")
        coords = planet["spatialLocation"]["address"]
        stocks = (_number(res.get("fer")), _number(res.get("cristal")), _number(res.get("ether")))
        if None in stocks:
            raise GameUiError("stocks de la planète incomplets")
        out.append(PlanetInfo(str(planet.get("name") or ""), str(coords), stocks, stock_source="api"))
    return [p for p in out if p.name]


def model_infos(state: dict) -> list[dict]:
    """Modèles de vaisseaux du joueur, avec l'effectif de la planète active (comme la page Assemblages du jeu)."""
    planets = checked_planets(state)
    active = next((p for p in planets if p.get("id") and p["id"] == state.get("activePlanetId")), None)
    if not active or not isinstance(active.get("ships"), dict):
        raise GameUiError("planète active ou effectifs des vaisseaux indisponibles")
    ships = active["ships"]
    models = model_names(planets)
    if not any("shipModels" in p for p in planets) or any(not integer(ships.get(mid, 0)) for mid in models):
        raise GameUiError("modèles ou effectifs des vaisseaux illisibles")
    return [
        {"name": str(m["name"]), "kind": _kind(m.get("role"), m.get("kind")), "owned": _count(ships.get(mid)),
         "planet": str(active.get("name") or ""), "role": str(m.get("role") or ""), "access": str(m.get("access") or "")}
        for mid, m in _unique_ship_models(state).items()
    ]


def _unique_ship_models(state: dict) -> dict[str, dict]:
    models: dict[str, dict] = {}
    for planet in state.get("planets") or []:
        for model in planet.get("shipModels") or []:
            if model.get("id") and model.get("name"):
                models.setdefault(model["id"], model)
    return models


def crew_model_infos(state: dict) -> list[dict]:
    """Besoins par vaisseau, dans le champ que le jeu utilise pour calculer ses propres équipages."""
    if not state.get("planets"):
        raise GameUiError("aucune planète reçue du jeu")
    models = []
    for model_id, model in _unique_ship_models(state).items():
        stats = model.get("stats")
        requirements = stats.get("crewReq", {}) if isinstance(stats, dict) else None
        if not isinstance(requirements, dict) or any(
            type(count) is not int or count < 0 for count in requirements.values()
        ):
            raise GameUiError(f"équipage illisible pour « {model['name']} »")
        models.append({
            "id": model_id,
            "name": model["name"],
            "crew": {unit: count for unit, count in requirements.items() if count},
        })
    return models


def _unit_counts(raw: object) -> dict[str, int]:
    """Un effectif absent ou illisible reste inconnu tant que le tableau ne l'a pas confirmé."""
    if not isinstance(raw, dict):
        return {}
    return {UNIT_IDS[k]: int(v) for k, v in raw.items()
            if k in UNIT_IDS and integer(v)}


def _jobs(planet: dict) -> dict[str, list[dict]]:
    """Ne publier que les travaux reconnus, sans compter deux fois une même ligne active."""
    jobs: dict[str, list[dict]] = {}
    now = time.time() * 1000
    for line in queue_lines(planet):
        kind, raw, end = line["type"], line.get("id"), line.get("finishTime")
        aliases = {"building": BUILDING_IDS, "unit": UNIT_IDS}.get(kind, {})
        if not isinstance(raw, str) or raw not in aliases or not integer(end) or end <= now:
            continue
        job = {"id": aliases[raw], "until": end / 1000}
        amount = line.get("quantity") if kind == "unit" else line.get("level")
        if integer(amount) and amount > 0:
            job["target"] = int(amount)
        rows = jobs.setdefault(kind, [])
        same = next((r for r in rows if r["id"] == job["id"] and r["until"] == job["until"]), None)
        if same:
            same.update(job)
        else:
            rows.append(job)
    return {k: sorted(rows, key=lambda r: r["until"]) for k, rows in jobs.items()}


def inventory_planets(state: dict) -> list[dict]:
    """Même forme que le relevé de la page Inventaire : nom, coordonnées, niveaux de bâtiments, effectifs de population."""
    out = []
    for planet in state.get("planets") or []:
        # Le jeu n'indique pas les bâtiments jamais construits : niveau 0 (comme la page Inventaire).
        buildings = planet.get("buildings")
        levels = {}
        if isinstance(buildings, dict):
            levels = {label: int(buildings.get(key, 0)) for key, label in BUILDING_IDS.items()
                      if integer(buildings.get(key, 0), 500)}
        units = _unit_counts(planet.get("groundUnits"))
        coords = (planet.get("spatialLocation") or {}).get("address") or ""
        row = {"name": str(planet.get("name") or ""), "coords": str(coords), "levels": levels, "units": units}
        resources = planet.get("resources")
        if isinstance(resources, dict):
            stocks = {key: _number(resources.get(key)) for key in ("fer", "cristal", "ether")}
            if None not in stocks.values():
                row["stocks"] = stocks
        # Les travaux actifs peuvent être fournis séparément de la file générale.
        if ends := queue_ends(planet):
            row["queue_ends"] = ends
            row["jobs"] = _jobs(planet)
        out.append(row)
    return [p for p in out if p["name"]]


def _number(value) -> float | None:
    return float(value) if type(value) in (int, float) and 0 <= value <= 10**18 else None


def _count(value) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _kind(*raws) -> str:
    """civil / militaire d'après les champs du modèle (le premier qui le dit). Vrai jeu (20/11) : `kind` vaut « component »
    pour tous les modèles, il ne renseigne pas ; `role` est essayé en premier."""
    for raw in raws:
        text = str(raw or "").lower()
        if text.startswith(("mil", "war", "comb", "att")):
            return "militaire"
        if text.startswith(("civ", "trans", "cargo", "util")):
            return "civil"
    return str(raws[0] or "") if raws else ""


class SessionChanged(GameUiError):
    """Un relevé interrompu par un changement de session ne doit pas reprendre sur un autre compte."""


class ApiEngine:
    """Lecture de l'état par `POST /join`, avec la session du navigateur de l'instance."""

    kind = "api"

    def __init__(self, bot, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.bot = bot
        self._transport = transport
        self._cache: tuple[float, dict, dict] | None = None

    def supports(self, feature_id: str) -> bool:
        return False  # lecture seule pour l'instant

    def clear_cache(self) -> None:
        self._cache = None

    def _session(self) -> tuple[str, dict[str, str]]:
        # Une adresse incomplète doit aussi bloquer le secours HTML au démarrage.
        page = getattr(self.bot, "_page", None)
        displayed = None
        if page is not None:
            if page.is_closed():
                raise SessionChanged("la page du jeu a été fermée")
            displayed = _page_universe(page.url)
            if not displayed:
                raise SessionChanged("l’adresse de la page ne permet pas de confirmer l’univers")
        session = getattr(self.bot, "api_session", None)
        if not session:
            raise GameUiError("aucune session du jeu à reprendre : connectez-vous et entrez dans l'univers")
        slug = universe_of(session["base"])
        if not slug:
            raise SessionChanged("le serveur de lecture n’est pas reconnu")
        if displayed is not None and displayed != slug:
            raise SessionChanged("la session de lecture ne correspond pas à l’univers affiché")
        return session["base"], dict(session["headers"])

    def _check_session(self, base: str, headers: dict[str, str]) -> None:
        if not self.bot.api_session:
            raise SessionChanged("session fermée pendant le relevé")
        current, current_headers = self._session()
        if current != base or current_headers.get("authorization") != headers.get("authorization"):
            raise SessionChanged("session modifiée pendant le relevé")

    async def state(self, fresh: bool = False) -> dict:
        base, headers = self._session()
        session = self.bot.api_session
        if (not fresh and self._cache and self._cache[2] is session
                and time.monotonic() - self._cache[0] < STATE_CACHE_SECONDS):
            return self._cache[1]
        self._cache = None
        headers["content-type"] = "application/json"
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
                response = await client.post(f"{base}/join", headers=headers, json={})
        except httpx.HTTPError as exc:
            self._check_session(base, headers)
            raise GameUiError(f"l'API du jeu ne répond pas ({type(exc).__name__})") from exc
        self._check_session(base, headers)
        if response.status_code in (401, 403):
            raise GameUiError("l'API du jeu refuse la session (jeton expiré : la page doit se reconnecter)")
        if response.status_code != 200:
            raise GameUiError(f"l'API du jeu a répondu {response.status_code}")
        try:
            state = response.json()["state"]
        except (ValueError, KeyError, TypeError) as exc:
            raise GameUiError("réponse de l'API illisible") from exc
        if not isinstance(state, dict):
            raise GameUiError("réponse de l'API illisible")
        self._cache = (time.monotonic(), state, session)
        return state

    async def scan_planets(self) -> list[PlanetInfo]:
        return planet_infos(await self.state(fresh=True))

    async def scan_models(self) -> list[dict]:
        state = await self.state(fresh=True)
        models = model_infos(state)
        supervisor = getattr(self.bot, "supervisor", None)
        if models and supervisor is not None:
            self._check_shipyards(state, supervisor.scanned_planets)
        return models

    def _check_shipyards(self, state: dict, known: list[dict]) -> None:
        """Vérifie les assemblages sur la réponse du scan, sans lancer de passage ni invalider le catalogue."""
        try:
            ships = production(state, "ships", known)
        except GameUiError as exc:
            self.bot.log(f"Assemblages · modèles lus, contrôle des stocks et des files impossible ({exc}).", "warn")
            return
        nullable = [key for key in QUEUE_FIELDS if any(key in p and p[key] is None for p in state["planets"])]
        detail = f" Valeur nulle (null) observée pour {', '.join(nullable)}." if nullable else ""
        self.bot.log(f"Assemblages · lecture directe des stocks et des files sur {len(ships.counts)} planète(s).{detail}")

    async def scan_crew_models(self) -> list[dict]:
        return crew_model_infos(await self.state(fresh=True))

    async def read_inventory(self) -> tuple[list[dict], dict[str, int]]:
        state = await self.state(fresh=True)
        checked_planets(state)
        return inventory_planets(state), research_levels(state)

    async def scan_economy(self) -> tuple[list[PlanetInfo], tuple[list[dict], dict[str, int]]]:
        """Les stocks et l'inventaire d'une décision proviennent de la même réponse."""
        state = await self.state(fresh=True)
        return planet_infos(state), (inventory_planets(state), research_levels(state))

    async def read_production(self, feature: str, known: list[dict]) -> Production:
        return production(await self.state(fresh=True), feature, known)


def api_session_from_request(url: str, headers: dict[str, str], *, page_url: str | None = None) -> dict | None:
    """Ne reprendre que les appels de jeu authentifiés de l’univers affiché."""
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    slug = universe_of(base)
    # Le forum commun passe par un serveur de jeu, y compris depuis les autres univers.
    if not slug or parts.path == "/platform" or parts.path.startswith("/platform/"):
        return None
    if page_url is not None and _page_universe(page_url) != slug:
        return None
    kept = {k.lower(): v for k, v in headers.items() if k.lower() in FORWARDED_HEADERS}
    if not kept.get("authorization", "").strip():
        return None
    return {"base": base, "headers": kept}

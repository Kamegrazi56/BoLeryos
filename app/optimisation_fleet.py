"""Approvisionnement des chantiers pilotés, uniquement par flotte spatiale."""

from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import dataclass

from .fleet_funding import Offer, plan
from .funding_diagnostics import quantities
from .numbers import norm
from .optimisation_pass import _check
from .optimisation_rules import LABELS, RESOURCES, output, valid
from .planets import GameUiError, Interrupted
from .scan_cache import is_fresh
from .transport_ships import SHIP_ROWS_JS, parse_available
from .transporter import HUMAN_EXTRA_SECONDS, TRAVEL_TIME_JS, TransportPass, parse_travel
from .transports import RESOURCES as GAME_KEYS

GAME = dict(zip(RESOURCES, GAME_KEYS))


def _unique_by_name(rows: list[dict]) -> dict[str, dict]:
    """Le formulaire de vol ne donne que le nom du modèle. Un homonyme est ambigu."""
    names = [norm(row.get("name") or "") for row in rows]
    counts = Counter(names)
    return {name: row for name, row in zip(names, rows) if name and counts[name] == 1}


def civil_models(models: list[dict]) -> set[str]:
    return {name for name, model in _unique_by_name(models).items() if norm(model.get("kind", "")) == "civil"}


def resources(values: dict) -> Counter:
    return Counter({GAME[k]: math.ceil(v) for k, v in values.items() if k in GAME and valid(v)})


def reserve(row: dict, study: dict, active: set[str]) -> Counter:
    """Un surplus ne peut pas financer deux projets sur des planètes différentes."""
    kept = resources(row["building"].get("cost", {}))
    if "researches" in active and study.get("planet") == row["name"]:
        kept += resources(study.get("cost", {}))
    if "populations" in active:
        kept += resources(row["army"].get("cost", {}))
    return kept


def local_delay(missing: Counter, hourly: dict, observed: dict) -> float:
    """Le taux mesuré peut intégrer un bonus absent de l'estimation de base."""
    rates = {k: max(observed.get(k, 0), hourly.get(key, 0) / 3600) for key, k in GAME.items()}
    return max((qty / rates[k] if rates[k] > 0 else math.inf for k, qty in missing.items()), default=0.)


@dataclass
class Route:
    ships: list[str]
    duration: float
    offer: Offer

    def delay(self, trips: int) -> float:
        return (2 * trips - 1) * self.duration + trips * max(HUMAN_EXTRA_SECONDS)


def fastest(routes: dict[str, Route], missing: Counter, slots: int, delay: float) -> dict[str, Counter]:
    """Essayer les heures de livraison dans l'ordre, avec le retour entre deux départs."""
    options = sorted((r.delay(i), name, i) for name, r in routes.items()
                     for i in range(1, r.offer.trips + 1) if r.delay(i) < delay)
    offers = {}
    for _, name, count in options:
        r = routes[name]
        offers[name] = Offer(r.offer.stocks, r.offer.reserve, r.offer.capacity, trips=count)
        if sum(o.total_capacity for o in offers.values()) < sum(missing.values()):
            continue
        orders = plan(offers, missing, 0, slots, exact=True)
        if orders:
            return orders
    return {}


class OptimisationFleet(TransportPass):
    """Partage les vols réels et leur suivi avec Constructions, jamais ses réglages."""

    def begin_pass(self, data: dict, revision: int) -> None:
        self.data = data
        self.revision = revision
        self._offers.clear()
        self._gave.clear()
        self._civil_models: set[str] | None = None
        self.counter_errors = self.bot.transporter.counter_errors
        self.departures = 0
        reports = self.bot.optimisation.deliveries
        self.bot.optimisation.deliveries = {k: v for k, v in reports.items() if self.arrival(k)}
        self.limit = self.bot.optimisation.policy.max_trips

    def _check_policy(self) -> None:
        _check(self.bot, "constructions", self.revision)
        if not self.bot.optimisation.policy.fleet or not is_fresh(self.data["stocks_at"], 300):
            raise Interrupted("transport arrêté ou nouveau relevé nécessaire")

    def _stop_sending(self) -> None:
        try:
            self.bot.optimisation.save(fleet=False)
        except OSError:
            self.bot.optimisation.error = True

    async def _fleet_holds(self, chosen: list[str] | None = None) -> tuple[dict[str, int], dict[str, int]]:
        """Relire les effectifs et classer les soutes libres à la mesure du trajet puis au départ."""
        rows = _unique_by_name(await self.page.evaluate(SHIP_ROWS_JS))
        civil = self._civil_models or set()
        available = parse_available([row for name, row in rows.items() if row["fleet"] and name in civil])
        holds = {}
        for ship, count in available.items():
            if not count or (chosen is not None and ship not in chosen):
                continue
            # La capacité brute inclut l'équipage et le relevé de Constructions peut dater.
            _, free = await self._measure_ship(ship)
            if free and free > 0:
                holds[ship] = free
        return available, dict(sorted(holds.items(), key=lambda item: item[1], reverse=True))

    def _display(self, row: dict, message: str, shipments: list[dict] | None = None,
                 planned: list[dict] | None = None) -> None:
        choice = row["building"]
        self.bot.optimisation.deliveries[row["name"]] = {
            "id": choice["id"], "target": choice["target"], "at": time.time(),
            "message": message, "shipments": shipments or [], "planned": planned or [],
        }

    async def _need(self, row: dict) -> Counter:
        target, choice = row["name"], row["building"]
        key, level = choice["id"], choice["target"]
        builder = self.bot.builder
        end, cards = await builder._construction_cards(target, [{"building": key}])
        if end or any(c.busy for _, c in cards.values()):
            builder._note(target, end=end, loop=not end)
            raise GameUiError("Chantier déjà occupé.")
        entry = cards.get(norm(LABELS[key]))
        if not entry or entry[1].level != level - 1 or not entry[1].has_upgrade:
            raise GameUiError("Niveau ou bâtiment à vérifier.")
        costs = entry[1].costs
        caps = await builder._capacities(target)
        if (not resources(choice["cost"]).keys() <= costs.keys() or not caps
                or any(not valid(v) or v <= 0 or caps.get(k, 0) < v for k, v in costs.items())):
            raise GameUiError("Coût ou capacité des hangars à vérifier.")
        stocks, rates, _ = await builder._stocks_timed()
        if any(not valid(stocks.get(k)) for k in costs) or await builder._left_planet(target):
            raise GameUiError("Stocks de la destination à vérifier.")
        missing = Counter({k: math.ceil(v - stocks[k]) for k, v in costs.items() if stocks[k] < v})
        # Le prix réel peut être plus bas que le catalogue (bonus de compte).
        choice["cost"] = {key: math.ceil(costs[k]) for key, k in GAME.items() if k in costs}
        choice["measured"] = True
        hourly = output(row["levels"], self.data["technologies"], row["units"].get("mineur", 0))
        self.deadline = time.time() + local_delay(missing, hourly, rates)
        return missing

    def _candidate(self, row: dict, target: str, missing: Counter) -> Offer | None:
        donor = row["name"]
        control = self.bot.optimisation
        if (donor == target or not control.active("constructions", donor) or not row["trusted"]
                or donor in self._gave or donor in self.bookings
                or donor in control.priorities() or self.trips.returning(target, donor)):
            return None
        remaining = self.trips.remaining(target, donor, self.limit)
        active = {fid for fid in ("researches", "populations") if control.active(fid, donor)}
        kept = reserve(row, self.data["research"], active)
        stocks = Counter({GAME[k]: math.floor(v) for k, v in row["stock"].items()})
        if remaining and (stocks - kept) & missing:
            return Offer(stocks, kept, 0, trips=remaining)
        return None

    async def _measure_route(self, donor: str, target: str, offer: Offer, missing: Counter) -> Route | None:
        await self._open_transport("FLEET")
        await self._select_planet(donor)
        await self._settle(donor)
        if not await self._pick_target(target, self._coords(target)):
            return None
        current = await self._stocks()
        if any(not valid(current.get(k)) for k in GAME_KEYS):
            return None
        offer.stocks &= Counter({k: math.floor(current[k]) for k in GAME_KEYS})
        useful = offer.available(False) & missing
        if not useful:
            return None
        available, holds = await self._fleet_holds()
        if not holds:
            return None
        ships = list(holds)
        offer.capacity = sum(holds[s] * available[s] for s in ships)
        # Le jeu n'affiche le temps de trajet qu'avec une cargaison valide.
        await self._set_quantity(ships[0], 1)
        await self._fill_cargo({next(iter(useful)): 1})
        duration = parse_travel(await self.page.evaluate(TRAVEL_TIME_JS))
        return Route(ships, duration, offer) if duration else None

    async def _routes(self, target: str, missing: Counter) -> dict[str, Route]:
        routes = {}
        for row in self.data["planets"]:
            self._check_policy()
            offer = self._candidate(row, target, missing)
            if not offer:
                continue
            if self._civil_models is None:
                # La catégorie est commune aux planètes, contrairement aux effectifs du chantier.
                self._civil_models = civil_models(await self.bot.engine.scan_models())
                self._check_policy()
            if not self._civil_models:
                raise GameUiError("Aucun modèle civil identifié au chantier spatial.")
            donor = row["name"]
            try:
                route = await self._measure_route(donor, target, offer, missing)
            except GameUiError as exc:
                self.bot.log(f"Optimisation · {donor} écartée ({exc}).", "warn", event=True)
                continue
            if route:
                routes[donor] = route
        return routes

    async def _check_departure(self, donor: str, target: str, objective: tuple[str, int],
                               settings: dict) -> str:
        """Dernière lecture sur le formulaire réel, juste avant le clic de lancement."""
        room, _ = await self._room(target)
        if room <= 0 or self.trips.returning(target, donor) or not self.trips.remaining(target, donor, self.limit):
            return "Aucune place ou voyage disponible."
        if await self._left_planet(donor) or not await self._target_set(self._coords(target)):
            return "Origine ou destination modifiée."
        if not self._travel or time.time() + self._travel + max(HUMAN_EXTRA_SECONDS) >= self.deadline:
            return "Le gain de temps sur la production locale n’est plus assuré."
        self._check_policy()
        if not all(self.bot.optimisation.active("constructions", name) for name in (donor, target)):
            raise Interrupted("pilotage des constructions arrêté sur le trajet")
        self._reserve_flight(donor, target, objective)
        return ""

    async def _dispatch(self, row: dict, routes: dict[str, Route], orders: dict[str, Counter]) -> None:
        target, choice = row["name"], row["building"]
        objective = (choice["id"], choice["target"])
        self._purpose = f"Optimisation · {choice['label']} niveau {choice['target']}"
        shipments = []
        planned = [{"donor": name, "cargo": dict(cargo), "arrival": time.time() + routes[name].duration}
                   for name, cargo in orders.items()]
        self._display(row, "Vérification avant départ", planned=planned)
        for donor, cargo in orders.items():
            self._check_policy()
            route = routes[donor]
            self._offers[donor] = route.offer
            sent, why = await self._send(donor, target, self._coords(target), dict(cargo), "FLEET",
                                         route.ships, objective, {"max_trips": self.limit})
            if not sent:
                self._display(row, why or "Départ non confirmé.", shipments)
                return
            self.departures += 1
            shipments.append({"donor": donor, "cargo": sent, "arrival": time.time() + self._travel})
            self._display(row, "Transport spatial confirmé", shipments, planned[len(shipments):])

    async def supply_project(self, row: dict) -> None:
        target = row["name"]
        if self.arrival(target) or target in self._gave or self.bot.builder._occupied(target):
            return
        if not self._coords(target):
            self._display(row, "Coordonnées inconnues.")
            return
        try:
            missing = await self._need(row)
            if not missing:
                row["building"]["status"] = "Finançable"
                return
            routes = await self._routes(target, missing)
            if not routes:
                self._display(row, "Aucun surplus transportable avec un vaisseau civil disponible et un trajet connu.")
                return
            room, why = await self._room(target)
            delay = self.deadline - time.time()
            orders = fastest(routes, missing, room, delay)
            if not orders:
                reason = "La production locale est plus rapide." if fastest(routes, missing, room, math.inf) else (
                    "Soutes ou surplus insuffisants pour couvrir " + quantities(missing) + ".")
                self._display(row, why if not room else reason)
                return
            await self._dispatch(row, routes, orders)
        except Interrupted:
            previous = self.bot.optimisation.deliveries.get(target, {})
            self._display(row, "Transport interrompu. Relevé nécessaire.", previous.get("shipments"))
            raise
        except GameUiError as exc:
            previous = self.bot.optimisation.deliveries.get(target, {})
            self._display(row, str(exc), previous.get("shipments"))
            self.bot.log(f"Optimisation · transport vers {target} suspendu ({exc}).", "warn", event=True)
        finally:
            if arrival := self.arrival(target):
                self.bot.builder._note(target, wait=arrival)

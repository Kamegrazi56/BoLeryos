"""Exécute le même calcul que la page, sous le verrou du passage déjà planifié."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from playwright.async_api import Error as PlaywrightError

from .engine import economic_read
from .features import IncompletePass
from .numbers import norm
from .optimisation_control import CATALOG
from .optimisation_rules import LABELS, RESOURCES, valid
from .optimisation_snapshot import snapshot
from .planets import GameUiError, Interrupted
from .queue_clock import read_queue_end
from .scan_cache import is_fresh

if TYPE_CHECKING:
    from .bot import BotSession


class Deferred(Exception):
    """Le jeu ne confirme plus le conseil. Recalculer au prochain passage."""


class _Paused(Interrupted):
    """Le joueur ou son planning a arrêté le pilotage."""


def automatic(bot: BotSession, domain: str) -> bool:
    control = getattr(bot, "optimisation", None)
    return bool(control and (control.error or control.manages(domain)))


def reserved(bot: BotSession, name: str) -> bool:
    control = getattr(bot, "optimisation", None)
    return bool(control and name in control.priorities())


def list_paused(bot: BotSession, domain: str, planet: str) -> bool:
    return automatic(bot, domain) or reserved(bot, planet)


def suspend(bot: BotSession, domain: str) -> None:
    if automatic(bot, domain):
        bot.optimisation.suspend(domain)
    else:
        bot.scheduler.update(domain, {"enabled": False})


def _check(bot: BotSession, domain: str, revision: int, planet: str | None = None) -> None:
    if (not bot.scheduler.on or not bot.optimisation.active(domain, planet)
            or bot.optimisation.policy.revision != revision):
        raise _Paused("pilotage arrêté ou priorités modifiées")
    if reason := bot.feature_pause(domain):
        raise _Paused(reason)
    if reason := bot.supervisor.game_blocker():
        raise Interrupted(reason)


def _reserved(bot: BotSession, domain: str, row: dict) -> dict:
    """Protéger les dépenses en amont même si le prix affiché diffère du catalogue."""
    total = dict.fromkeys(RESOURCES, 0)
    for fid, key in (("constructions", "building"), ("populations", "army")):
        if fid == domain:
            break
        choice = row[key]
        if bot.optimisation.active(fid, row["name"]):
            for resource, amount in choice.get("cost", {}).items():
                total[resource] += amount
    return total


@dataclass
class Payment:
    domain: str
    revision: int
    row: dict
    choice: dict
    study: dict
    read_at: float
    confirmed: str | None = field(default=None, init=False)
    total: dict[str, float] = field(default_factory=dict, init=False)

    def record_debit(self, bot: BotSession, sentence: str) -> None:
        """Le débit est acquis même si la lecture suivante échoue."""
        self.confirmed = sentence
        control = bot.optimisation
        if self.domain != "constructions" or control.policy.revision != self.revision:
            return
        order = control.priorities().get(self.row["name"])
        if (order and order.domain == self.domain and order.item == self.choice["id"]
                and order.target == self.choice["target"]):
            control.save(orders=[item for item in control.policy.orders if item != order])
            self.revision = control.policy.revision

    async def verify(self, runner, qty: int = 1, unit: dict | None = None) -> None:
        """Relire la bonne carte et le solde juste avant de donner l'ordre au jeu."""
        bot, name = runner.bot, self.row["name"]
        _check(bot, self.domain, self.revision, name)
        if await runner._left_planet(name):
            raise Deferred("planète active différente")
        key = self.choice["id"]
        label = norm(LABELS[key])
        if self.domain == "populations":
            card = (await runner._read_pop_cards()).get(label)
            if (not card or card.queued or card.queue_busy or card.unreadable or not card.can or card.owned is None
                    or card.owned != self.row["units"].get(key) or not 1 <= qty <= self.choice["target"]
                    or unit is not None and (card.quantity != qty or qty > 1 and card.costs == unit)):
                raise Deferred("effectif, file ou quantité modifiés")
        else:
            if self.domain == "researches" and (
                    self.study.get("planet") != name or bot.optimisation.policy.research_planet not in ("", name)):
                raise Deferred("planète de recherche différente")
            cards = await runner._read_lab() if self.domain == "researches" else await runner._read_cards()
            card = cards.get(label)
            if (not card or card.busy or card.disabled or card.level != self.choice["target"] - 1
                    or await read_queue_end(runner.page) is not None):
                raise Deferred("niveau ou file à vérifier")
        names = {"Fer": "fer", "Cristal": "cristal", "Éther": "ether"}
        stocks = {names.get(k, k): v for k, v in (await runner._stocks()).items()}
        costs = {names.get(k, k): v for k, v in card.costs.items()}
        reserve = _reserved(bot, self.domain, self.row)
        if not costs or not self.choice["cost"].keys() <= costs.keys() or unit and not unit.keys() <= card.costs.keys():
            raise Deferred("prix incomplet")
        # Après saisie le jeu affiche le prix du lot, réductions et arrondis déjà appliqués.
        for resource, price in costs.items():
            stock = stocks.get(resource)
            known = self.row["stock"].get(resource)
            if (resource not in reserve or not valid(stock) or not valid(known) or not valid(price) or price <= 0
                    or min(stock, known) < price + reserve[resource]):
                raise Deferred("prix ou ressources disponibles à vérifier")
        if not is_fresh(self.read_at, 300) or await runner._left_planet(name):
            raise Deferred("nouveau relevé nécessaire")
        _check(bot, self.domain, self.revision, name)
        self.total = card.costs


def _waiting(bot: BotSession, payment: Payment) -> bool:
    name = payment.row["name"]
    if payment.domain == "researches":
        return bot.researcher.next_due() is not None
    if payment.domain == "constructions":
        return bot.builder._occupied(name) or bool(bot.transporter.arrival(name))
    return bot.recruiter._cooldown.get((name, payment.choice["id"]), 0) > time.monotonic()


async def _launch(bot: BotSession, payment: Payment) -> str | None:
    name = payment.row["name"]
    key, target = payment.choice["id"], payment.choice["target"]
    if payment.domain == "researches":
        line = {"research": key, "level": target, "pilot": payment}
        return await bot.researcher._attempt(name, [line])
    if payment.domain == "constructions":
        line = {"building": key, "planet": name, "level": target, "pilot": payment}
        return await bot.builder._planet(name, [line], strict=True)
    runner = bot.recruiter
    await runner._open_staff()
    await runner._select_planet(name)
    await runner._settle(name, runner._cards_signature)
    line = {"population": key, "mode": "fixed", "amount": target, "pilot": payment}
    return await runner._line(name, line)


def _choices(plan: dict, domain: str) -> Iterator[tuple[dict, dict]]:
    for row in plan["planets"]:
        if domain == "researches":
            if row["name"] != plan["research"].get("planet"):
                continue
            choice = plan["research"]
        else:
            choice = row["building" if domain == "constructions" else "army"]
        if (choice["status"] == "Finançable" and choice.get("id") in CATALOG[domain]
                and type(choice.get("target")) is int and choice["target"] > 0):
            yield row, choice


async def _fresh_plan(bot: BotSession, domain: str) -> dict:
    revision = bot.optimisation.policy.revision
    _check(bot, domain, revision)
    # Les mineurs déterminent la production, les scientifiques la vitesse du laboratoire.
    units = None if domain == "populations" or bot.optimisation.active("populations") else frozenset(("mineur", "scientifique"))
    with economic_read(bot.engine, units=units):
        scan = await bot.supervisor.scan_locked("optimisation")
        if scan["error"] or not scan["planets"]:
            raise GameUiError("relevé des planètes indisponible")
        _check(bot, domain, revision)
        if not await bot.inventory_reader.update("optimisation"):
            raise GameUiError("inventaire indisponible")
    _check(bot, domain, revision)
    inventory = bot.inventory.get()
    seen = {p["name"]: p.get("coords") for p in scan["planets"]}
    names = {norm(name) for name in seen}
    if (len(names) != len(scan["planets"]) or len(names) != len(inventory["planets"])
            or seen.keys() != {p["name"] for p in inventory["planets"]}
            or any(p.get("coords") and seen[p["name"]] and p["coords"] != seen[p["name"]] for p in inventory["planets"])
            or not inventory["researches"] or inventory["error"] or not is_fresh(inventory["read_at"], 300)):
        raise GameUiError("inventaire incomplet ou planètes ambiguës")
    for order in bot.optimisation.complete(inventory):
        bot.log(f"Objectif atteint sur {order.planet} · {LABELS[order.item]} {order.target}.", event=True)
    if domain == "constructions":
        _reconcile_bookings(bot, inventory)
    if domain == "populations":
        _align_training(bot, inventory)
    plan = snapshot(bot)
    if plan["reading"] or not is_fresh(plan["stocks_at"], 300) or not is_fresh(plan["inventory_at"], 300):
        raise GameUiError("relevé à renouveler")
    return plan


def _align_training(bot: BotSession, inventory: dict) -> None:
    """La fin réelle du jeu remplace la marge de sécurité d'un lot déjà lancé."""
    for row in inventory["planets"]:
        end = row.get("queue_ends", {}).get("unit")
        if not end or end <= time.time():
            continue
        name = row["name"]
        batch = bot.recruiter.batches.get(name)
        if batch and batch[2] > time.time():
            key, qty, _ = batch
            jobs = row.get("jobs", {}).get("unit", [])
            if jobs and jobs[0]["id"] != key:
                continue
            bot.recruiter._cooldown[name, key] = time.monotonic() + end - time.time()
            bot.recruiter.batches[name] = (key, qty, end)


def _remember_queue(bot: BotSession, domain: str, plan: dict) -> None:
    """Repasser à la première fin connue, même pour les travaux commencés hors du bot."""
    if domain == "researches":
        ends = [plan["research"].get("until")]
    else:
        key = "building" if domain == "constructions" else "army"
        ends = [row[key].get("until") for row in plan["planets"] if bot.optimisation.active(domain, row["name"])]
        if domain == "populations":
            ends.extend(batch[2] for name, batch in bot.recruiter.batches.items() if bot.optimisation.active(domain, name))
    now = time.time()
    bot.optimisation.next_queue[domain] = min((t for t in ends if t and t > now), default=0.)


def _reconcile_bookings(bot: BotSession, inventory: dict) -> None:
    """Un ordre du joueur peut remplacer un projet dès que les ressources sont arrivées."""
    priorities = bot.optimisation.priorities()
    for row in inventory["planets"]:
        name = row["name"]
        objective = bot.transporter.bookings.get(name)
        if not objective or bot.transporter.arrival(name):
            continue
        order = priorities.get(name)
        if (row["levels"].get(objective[0], -1) >= objective[1]
                or order and order.domain == "constructions" and (order.item, order.target) != objective):
            bot.transporter.release(name)


async def _execute(bot: BotSession, payment: Payment, launched: list[str]) -> int:
    if _waiting(bot, payment):
        return payment.revision
    result = None
    try:
        result = await _launch(bot, payment)
    except Deferred as exc:
        bot.log(f"Optimisation sur {payment.row['name']} — {exc}.", event=True)
        return payment.revision
    finally:
        # Un seul ordre, que la lecture de la file ait abouti ou non.
        if sent := payment.confirmed or result:
            launched.append(sent)
    if payment.domain == "constructions":
        await bot.builder._remember(payment.row["name"])
    elif payment.domain == "populations":
        await bot.recruiter._remember(payment.row["name"], bot.recruiter._cards_signature)
    return payment.revision


async def _supply(bot: BotSession, data: dict, revision: int, launched: list[str]) -> None:
    fleet = bot.optimisation_fleet
    if not bot.optimisation.policy.fleet:
        return
    priorities = bot.optimisation.priorities()
    for row in sorted(data["planets"], key=lambda r: r["name"] not in priorities):
        choice = row["building"]
        if (bot.optimisation.active("constructions", row["name"]) and row["trusted"] and choice["status"] == "À financer"
                and choice.get("id") in CATALOG["constructions"]):
            _check(bot, "constructions", revision)
            await fleet.supply_project(row)
            if choice["status"] == "Finançable":
                payment = Payment("constructions", revision, row, choice, data["research"], data["inventory_at"])
                revision = fleet.revision = await _execute(bot, payment, launched)


async def run(bot: BotSession, domain: str) -> str:
    """Une action par planète ou une seule recherche, sans jamais écrire dans une liste."""
    if domain == "constructions":
        bot.transporter.counter_errors.clear()
    if bot.optimisation.error:
        raise IncompletePass("Optimisation illisible. Vérifiez les réglages avant la reprise")
    launched: list[str] = []
    fleet = None
    try:
        plan = await _fresh_plan(bot, domain)
        revision = bot.optimisation.policy.revision
        for row, choice in _choices(plan, domain):
            _check(bot, domain, revision)
            if not bot.optimisation.active(domain, row["name"]):
                continue
            payment = Payment(domain, revision, row, choice, plan["research"], plan["inventory_at"])
            revision = await _execute(bot, payment, launched)
        if domain == "constructions":
            fleet = bot.optimisation_fleet
            fleet.begin_pass(plan, revision)
            await _supply(bot, plan, revision, launched)
        _remember_queue(bot, domain, plan)
    except (Interrupted, GameUiError, PlaywrightError) as exc:
        count = len(launched) + (fleet.departures if fleet else 0)
        reason = "lecture du navigateur impossible" if isinstance(exc, PlaywrightError) else str(exc)
        result = f"Optimisation interrompue ({reason}), {count} ordre{'s' if count > 1 else ''} transmis"
        if isinstance(exc, _Paused) or bot._manual:
            return result
        raise IncompletePass(result) from exc
    if fleet and fleet.departures:
        launched.append(f"{fleet.departures} départ(s) de flotte confirmé(s)")
    return "Optimisation · " + (", ".join(launched) or "aucun ordre à transmettre")

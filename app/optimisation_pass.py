"""Exécute le même calcul que la page, sous le verrou du passage déjà planifié."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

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


def _check(bot: BotSession, domain: str, revision: int) -> None:
    if (not bot.scheduler.on or not bot.optimisation.active(domain)
            or bot.optimisation.policy.revision != revision):
        raise Interrupted("pilotage arrêté ou priorités modifiées")
    reason = bot.feature_pause(domain) or bot.supervisor.game_blocker()
    if reason:
        raise Interrupted(reason)


def _reserved(bot: BotSession, domain: str, row: dict, study: dict) -> dict:
    """Protéger les dépenses en amont même si le prix affiché diffère du catalogue."""
    earlier = {"constructions": row["building"], "researches": study if study.get("planet") == row["name"] else {}}
    total = dict.fromkeys(RESOURCES, 0)
    for fid, choice in earlier.items():
        if fid == domain:
            break
        if bot.optimisation.active(fid):
            for key, amount in choice.get("cost", {}).items():
                total[key] += amount
    return total


@dataclass(frozen=True)
class Payment:
    domain: str
    revision: int
    row: dict
    choice: dict
    study: dict
    read_at: float

    async def verify(self, runner, qty: int = 1) -> None:
        """Relire la bonne carte et le solde juste avant de donner l'ordre au jeu."""
        bot, name = runner.bot, self.row["name"]
        _check(bot, self.domain, self.revision)
        if await runner._left_planet(name):
            raise Deferred("planète active différente")
        key = self.choice["id"]
        label = norm(LABELS[key])
        if self.domain == "populations":
            card = (await runner._read_pop_cards()).get(label)
            if (not card or card.queued or card.unreadable or card.owned is None
                    or card.owned != self.row["units"].get(key) or qty != self.choice["target"]):
                raise Deferred("effectif, file ou quantité modifiés")
        else:
            cards = await runner._read_lab() if self.domain == "researches" else await runner._read_cards()
            card = cards.get(label)
            if (not card or card.busy or card.disabled or card.level != self.choice["target"] - 1
                    or await read_queue_end(runner.page) is not None):
                raise Deferred("niveau ou file à vérifier")
        names = {"Fer": "fer", "Cristal": "cristal", "Éther": "ether"}
        stocks = {names.get(k, k): v for k, v in (await runner._stocks()).items()}
        costs = {names.get(k, k): v for k, v in card.costs.items()}
        reserve = _reserved(bot, self.domain, self.row, self.study)
        if not costs or not self.choice["cost"].keys() <= costs.keys():
            raise Deferred("prix incomplet")
        for resource, price in costs.items():
            stock = stocks.get(resource)
            if (resource not in reserve or not valid(stock) or not valid(price) or price <= 0
                    or min(stock, self.row["stock"][resource]) < price * qty + reserve[resource]):
                raise Deferred("prix ou ressources disponibles à vérifier")
        if not is_fresh(self.read_at, 300) or await runner._left_planet(name):
            raise Deferred("nouveau relevé nécessaire")
        _check(bot, self.domain, self.revision)


async def _launch(bot: BotSession, payment: Payment) -> str | None:
    name = payment.row["name"]
    key, target = payment.choice["id"], payment.choice["target"]
    if payment.domain == "researches":
        if bot.researcher.next_due():
            return None
        line = {"research": key, "level": target, "pilot": payment}
        return await bot.researcher._attempt(name, [line])
    if payment.domain == "constructions":
        runner = bot.builder
        if runner._occupied(name) or bot.transporter.arrival(name):
            return None
        line = {"building": key, "planet": name, "level": target, "pilot": payment}
        result = await runner._planet(name, [line], strict=True)
        await runner._remember(name)
        return result
    runner = bot.recruiter
    if runner._cooldown.get((name, key), 0) > time.monotonic():
        return None
    await runner._open_staff()
    await runner._select_planet(name)
    await runner._settle(name, runner._cards_signature)
    line = {"population": key, "mode": "fixed", "amount": target, "pilot": payment}
    result = await runner._line(name, line)
    await runner._remember(name, runner._cards_signature)
    return result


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
    scan = await bot.supervisor.scan_locked("optimisation")
    if scan["error"] or not scan["planets"]:
        raise Interrupted("relevé des planètes indisponible")
    _check(bot, domain, revision)
    if not await bot.inventory_reader.update("optimisation"):
        raise Interrupted("inventaire indisponible")
    _check(bot, domain, revision)
    inventory = bot.inventory.get()
    seen = {p["name"]: p.get("coords") for p in scan["planets"]}
    names = {norm(name) for name in seen}
    if (len(names) != len(scan["planets"]) or len(names) != len(inventory["planets"])
            or seen.keys() != {p["name"] for p in inventory["planets"]}
            or any(p.get("coords") and seen[p["name"]] and p["coords"] != seen[p["name"]] for p in inventory["planets"])
            or not inventory["researches"] or inventory["error"] or not is_fresh(inventory["read_at"], 300)):
        raise Interrupted("inventaire incomplet ou planètes ambiguës")
    for order in bot.optimisation.complete(inventory):
        bot.log(f"Objectif atteint sur {order.planet} · {LABELS[order.item]} {order.target}.", event=True)
    if domain == "constructions":
        _reconcile_bookings(bot, inventory)
    plan = snapshot(bot)
    if plan["reading"] or not is_fresh(plan["stocks_at"], 300) or not is_fresh(plan["inventory_at"], 300):
        raise Interrupted("relevé à renouveler")
    return plan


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


def _release_order(bot: BotSession, payment: Payment) -> int:
    """Un débit constaté libère l'ordre ponctuel. La file conserve sa propre échéance."""
    control = bot.optimisation
    if payment.domain != "constructions" or bot.builder._unconfirmed or control.policy.revision != payment.revision:
        return payment.revision
    order = control.priorities().get(payment.row["name"])
    if (order and order.domain == payment.domain and order.item == payment.choice["id"]
            and order.target == payment.choice["target"]):
        control.save(orders=[item for item in control.policy.orders if item != order])
    return control.policy.revision


async def _execute(bot: BotSession, payment: Payment, launched: list[str]) -> int:
    try:
        result = await _launch(bot, payment)
    except Deferred as exc:
        bot.log(f"Optimisation sur {payment.row['name']} — {exc}.", event=True)
        return payment.revision
    if result:
        launched.append(result)
        return _release_order(bot, payment)
    return payment.revision


async def _supply(bot: BotSession, data: dict, revision: int, launched: list[str]) -> None:
    fleet = bot.optimisation_fleet
    fleet.begin_pass(data, revision)
    if not bot.optimisation.policy.fleet:
        return
    priorities = bot.optimisation.priorities()
    for row in sorted(data["planets"], key=lambda r: r["name"] not in priorities):
        choice = row["building"]
        if (row["trusted"] and choice["status"] == "À financer"
                and choice.get("id") in CATALOG["constructions"]):
            _check(bot, "constructions", revision)
            await fleet.supply_project(row)
            if choice["status"] == "Finançable":
                payment = Payment("constructions", revision, row, choice, data["research"], data["inventory_at"])
                revision = fleet.revision = await _execute(bot, payment, launched)
    if fleet.departures:
        launched.append(f"{fleet.departures} départ(s) de flotte confirmé(s)")


async def run(bot: BotSession, domain: str) -> str:
    """Une action par planète ou une seule recherche, sans jamais écrire dans une liste."""
    if domain == "constructions":
        bot.transporter.counter_errors.clear()
    if bot.optimisation.error:
        return "Optimisation illisible. Vérifiez les réglages avant la reprise."
    launched = []
    try:
        plan = await _fresh_plan(bot, domain)
        revision = bot.optimisation.policy.revision
        for row, choice in _choices(plan, domain):
            _check(bot, domain, revision)
            payment = Payment(domain, revision, row, choice, plan["research"], plan["inventory_at"])
            revision = await _execute(bot, payment, launched)
        if domain == "constructions":
            await _supply(bot, plan, revision, launched)
    except Interrupted as exc:
        return f"Optimisation interrompue ({exc}), {len(launched)} ordre(s) transmis"
    except GameUiError as exc:
        bot.log(f"Optimisation interrompue ({exc}).", "warn", event=True, kind="failure")
        return f"Optimisation interrompue, {len(launched)} ordre(s) transmis"
    return "Optimisation · " + (", ".join(launched) or "aucun ordre à transmettre")

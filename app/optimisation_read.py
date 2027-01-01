"""Relevé des fiches du jeu pour Optimisation, sans achat ni modification des listes."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .numbers import norm
from .optimisation_rules import BUILD_COST, LABELS, SCIENCE_COST, UNIT_COST, valid
from .planets import GameUiError, Interrupted
from .populations import POPULATIONS
from .queue_clock import READ_QUEUE_JS, read_queue_end
from .roi import PRODUCER_IDS
from .scan_cache import is_fresh

if TYPE_CHECKING:
    from .bot import BotSession


_RESOURCES = {"Fer": "fer", "Cristal": "cristal", "Éther": "ether"}
_BUILDINGS = [{"building": key} for key in BUILD_COST]
_TABS = {tab: [p.label for p in POPULATIONS if p.tab == tab] for tab in dict.fromkeys(p.tab for p in POPULATIONS)}


@dataclass
class PlanetPrices:
    coords: str
    cards: dict[str, dict] = field(default_factory=dict)
    building_end: float | None = None
    busy: bool = False
    training: bool = False
    training_end: float | None = None
    building_job: dict = field(default_factory=dict)
    training_jobs: list[dict] = field(default_factory=list)

    def collect(self, cards: dict, catalogue: dict) -> None:
        for key in catalogue:
            card = cards.get(norm(LABELS[key]))
            if not card or not card.costs or getattr(card, "unreadable", None):
                continue
            if any(k not in _RESOURCES or not valid(v) or v <= 0 for k, v in card.costs.items()):
                continue
            if any(amount and resource not in card.costs for resource, amount in zip(_RESOURCES, catalogue[key])):
                continue
            entry = {"costs": {_RESOURCES[k]: v for k, v in card.costs.items()}}
            if key in UNIT_COST:
                if card.quantity:
                    continue  # Le champ rempli ferait passer le total pour un prix unitaire.
                entry["duration_s"] = card.unit_seconds
            if key not in UNIT_COST:
                if type(card.level) is not int:
                    continue
                entry.update(level=card.level, pending=card.pending, duration_s=card.duration_s)
            if key in PRODUCER_IDS:
                entry["coords"] = self.coords
            self.cards[key] = entry


@dataclass
class Readings:
    """Les tarifs complémentaires restent dans la mémoire de cette seule instance."""

    at: float | None = None
    planets: dict[str, PlanetPrices] = field(default_factory=dict)
    science_end: float | None = None
    progress: str = ""
    error: str = ""

    def for_planet(self, name: str, coords: str, now: float) -> PlanetPrices | None:
        prices = self.planets.get(name)
        if prices and prices.coords == coords and is_fresh(self.at, 86400, now):
            return prices
        return None


async def _buildings(bot: BotSession, name: str, prices: PlanetPrices) -> None:
    builder = bot.builder
    end, entries = await builder._construction_cards(name, _BUILDINGS)
    cards = {label: card for label, (_, card) in entries.items()}
    if not cards:
        raise GameUiError("fiches des bâtiments indisponibles")
    prices.collect(cards, BUILD_COST)
    prices.building_end = end
    prices.busy = any(card.busy or card.pending for card in cards.values())
    if end:
        job = (await builder.page.evaluate(READ_QUEUE_JS)).get("building", {})
        for key in BUILD_COST:
            if norm(job.get("name", "")) == norm(LABELS[key]):
                prices.building_job = {"id": key, "target": job["level"]}
                break
    await builder._remember(name)


async def _research(bot: BotSession, name: str, prices: PlanetPrices) -> float | None:
    reader = bot.researcher
    await reader._open_lab()
    await reader._select_planet(name)
    await reader._settle(name)
    cards = await reader._read_tab("Civil")
    if await reader._left_planet(name):
        raise GameUiError("planète du laboratoire à vérifier")
    prices.collect(cards, SCIENCE_COST)
    end = await read_queue_end(reader.page)
    await reader._remember(name)
    return end


async def _population(bot: BotSession, name: str, prices: PlanetPrices) -> None:
    reader = bot.recruiter
    await reader._open_staff()
    await reader._select_planet(name)
    await reader._settle(name, reader._cards_signature)
    for tab, labels in _TABS.items():
        await reader._guard()
        cards = await reader._cards_of(tab, labels[0])
        if await reader._left_planet(name) or not any(norm(label) in cards for label in labels):
            raise GameUiError("fiches de population indisponibles")
        prices.collect(cards, UNIT_COST)
        prices.training |= any(card.queued > 0 for card in cards.values())
        for key in UNIT_COST:
            card = cards.get(norm(LABELS[key]))
            if card and card.queued and LABELS[key] in labels:
                prices.training_jobs.append({"id": key, "target": card.queued})
    if prices.training:
        prices.training_end = await read_queue_end(reader.page)
    await reader._remember(name, reader._cards_signature)


def _check_session(bot: BotSession) -> None:
    if reason := bot.supervisor.game_blocker():
        raise Interrupted(reason)


async def refresh(bot: BotSession) -> int:
    """L'appelant détient bot.work. Publier les prix seulement après la dernière lecture."""
    state = bot.optimisation.readings
    state.progress = "Lecture des planètes…"
    scan = await bot.supervisor.scan_locked("optimisation")
    rows = scan["planets"]
    if scan["error"] or not rows or len({norm(row["name"]) for row in rows}) != len(rows):
        raise GameUiError("relevé des planètes incomplet")
    results = {r["name"]: PlanetPrices(r.get("coords", "")) for r in rows}
    study = None
    for title, visit in (("Bâtiments", _buildings), ("Recherche civile", _research), ("Population", _population)):
        for index, (name, prices) in enumerate(results.items(), 1):
            _check_session(bot)
            state.progress = f"{title} · planète {index} sur {len(results)}"
            end = await visit(bot, name, prices)
            if end:
                study = end
    _check_session(bot)
    state.progress = "Lecture des stocks et de l’inventaire…"
    inventory = await bot.inventory_reader.update("optimisation")
    _check_session(bot)
    expected = {name: prices.coords for name, prices in results.items()}
    if (not inventory or len(inventory) != len(results) or not bot.inventory.get()["researches"]
            or {r["name"]: r.get("coords", "") for r in inventory} != expected):
        raise GameUiError("inventaire incomplet ou planètes différentes")
    mines = {name: {k: v for k, v in p.cards.items() if k in PRODUCER_IDS} for name, p in results.items()}
    if not any(mines.values()):
        raise GameUiError("aucun prix de mine lisible")
    bot.roi.set(mines)
    state.at, state.planets, state.science_end, state.error = time.time(), results, study, ""
    return len(results)

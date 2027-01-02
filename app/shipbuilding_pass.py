"""Relevé et exécution des lots de Construction vaisseaux sur le chantier du jeu."""

from __future__ import annotations

import asyncio

from playwright.async_api import Error as BrowserError
from playwright.async_api import TimeoutError as BrowserTimeout
from pydantic import ValidationError

from . import log_context
from .api_engine import UNIT_IDS, _kind
from .components import COMPONENT_LABELS
from .economy_state import PART_IDS, integer, queue_lines
from .engine import describe_unsupported
from .fleet_calculator import SCAN
from .planets import GameUiError, Interrupted
from .quantity_pass import LaunchCheck
from .shipbuilding import AssemblyChange, Change, Launch, Order, Orders, WorkshopStore, YardReport
from .shipyard import ComponentPass, ShipPass

STAFF_MAX_AGE = 5 * 60


def _format_error(exc: ValidationError) -> str:
    """Les clés des effectifs et des recettes sont des données du compte."""
    error = exc.errors(include_input=False, include_context=False, include_url=False)[0]
    path = ""
    for field in error["loc"]:
        if isinstance(field, int):
            path += f"[{field}]"
        else:
            path += ("." if path else "") + field
            if field in {"staff", "dock", "crew", "parts"}:
                break
    return f"Format du chantier invalide ({path or 'catalogue'}, {error['type']})."


def _inventory_staff(report: YardReport, jobs: set[str], rows: list[dict]) -> dict[tuple[str, str], int]:
    """Les colonnes peuvent changer d'ordre. Seul un couple nom et coordonnées unique est fiable."""
    counts = {}
    for planet in report.planets:
        matches = [row for row in rows if row.get("name") == planet.name and row.get("coords") == planet.coords]
        if len(matches) != 1 or not isinstance(matches[0].get("units"), dict):
            continue
        for key in jobs:
            count = matches[0]["units"].get(UNIT_IDS[key])
            if type(count) is int and 0 <= count <= 2**53 - 1:
                counts[planet.name, key] = count
    return counts


class Workshop:
    def __init__(self, bot, data_dir: str | None) -> None:
        self.bot = bot
        self.store = WorkshopStore(data_dir)
        self.running = False
        self.ships: ShipPass = bot.shipper
        self.parts = ComponentPass(bot, bot.components)

    def scope(self) -> str:
        return self.bot.supervisor._scope()

    def payload(self) -> dict:
        data = self.store.read(self.scope())
        payload = data.model_dump()
        for key, lots in (("queue", data.queue), ("assemblies", data.assemblies)):
            for row, lot in zip(payload[key], lots):
                row["stale"] = not data.report or not lot.matches(data.report)
        return {**payload, "persistent": self.store.persistent, "running": self.running}

    def change(self, change: Change | AssemblyChange) -> None:
        if self.running:
            raise ValueError("Le chantier est occupé. Réessayez après le passage.")
        scope = self.scope()
        data = self.store.read(scope)
        data.change(change)
        self.store.save(scope, data)

    async def _read_report(self) -> YardReport:
        try:
            raw = await asyncio.wait_for(self.bot._page.evaluate(SCAN, "workshop"), timeout=15)
        except (TimeoutError, BrowserTimeout):
            raise GameUiError("Délai de lecture du chantier dépassé. Relancez le scan.") from None
        except BrowserError:
            raise GameUiError("Erreur du navigateur pendant la lecture du chantier. Rouvrez le chantier.") from None
        if raw is None:
            raise GameUiError("Aucun relevé reçu du jeu. Rouvrez le chantier et relancez le scan.")
        if isinstance(raw, dict) and raw.get("error") == "conflicting_model":
            raise GameUiError("Deux planètes présentent des fiches contradictoires pour un même modèle.")
        try:
            return YardReport.model_validate(raw, context={"scan": True})
        except ValidationError as exc:
            raise GameUiError(_format_error(exc)) from None

    async def _complete_staff(self, report: YardReport, scope: str) -> None:
        """Le chantier peut omettre un métier à zéro. Seul un effectif confirmé comble le manque."""
        jobs = {key for model in report.models for key, n in (model.crew or {}).items() if n and key in UNIT_IDS}
        missing = {(p.name, key): p for p in report.planets for key in jobs if p.staff.get(key) is None}
        if not missing:
            return
        rows = self.bot.inventory.recent_planets(scope, STAFF_MAX_AGE)
        counts = _inventory_staff(report, jobs, rows or [])
        if any(cell not in counts for cell in missing):
            # Un autre passage a pu relever seulement certains métiers. Le scan détient déjà le verrou du bot.
            rows = await self.bot.inventory_reader.update("chantier")
            await self.ships._guard()
            if scope != self.scope():
                raise Interrupted("changement de compte ou d’univers")
            counts.update(_inventory_staff(report, jobs, rows or []))
        for (name, key), planet in missing.items():
            if (name, key) in counts:
                planet.staff[key] = counts[name, key]

    async def scan(self, scope: str, source: str) -> Orders:
        supervisor = self.bot.supervisor
        await self.ships._guard()
        report = await self._read_report()
        await self.ships._guard()
        if scope != self.scope():
            raise Interrupted("changement de compte ou d’univers")
        known = supervisor.scanned_planets
        actual = {p.name: p.coords for p in report.planets}
        if known and (len(known) != len(actual) or any(
            p["name"] not in actual or (p.get("coords") and p["coords"] != actual[p["name"]]) for p in known
        )):
            raise GameUiError("les planètes diffèrent du dernier relevé. Relancez le scan des planètes")
        await self._complete_staff(report, scope)
        data = self.store.read(scope)
        data.report = report
        self.store.save(scope, data)
        active = report.planet(report.active)
        if active and source == "manuel":
            supervisor.remember_models([
                {"name": m.name, "kind": _kind(m.role), "role": m.role,
                 "owned": active.dock.get(m.id, 0), "planet": active.name} for m in report.models
            ], source)
        return data

    async def run_once(self, launch: Launch) -> str:
        """Traiter uniquement les lignes affichées au clic, dans l'ordre enregistré."""
        if self.running:
            raise ValueError("Un lancement est déjà en cours.")
        if not self.bot.engine.supports("ships"):
            raise ValueError(describe_unsupported(self.bot.engine, "Construction vaisseaux"))
        scope = self.scope()
        data = self.store.read(scope)
        data.check_revision(launch.revision)
        ids = set(launch.ids)
        if len(ids) != len(launch.ids) or not ids.issubset(row.id for row in data.queue):
            raise ValueError("Vérifiez les demandes à lancer. La sélection est invalide.")
        self.running = True
        try:
            with log_context.for_feature("ships"):
                data = await self.scan(scope, "lancement")
                result = await self._process(scope, data, ids)
                self.bot.log(f"Construction vaisseaux · {result}", event=True)
                return result
        except BrowserError:
            raise GameUiError("Le navigateur a interrompu le lancement. Vérifiez le chantier.") from None
        finally:
            self.running = False

    async def _process(self, scope: str, data: Orders, ids: set[str]) -> str:
        report = data.report
        if not report:
            raise GameUiError("aucun relevé du chantier")
        launched = 0
        paused = 0
        for order in [row for row in data.queue if row.id in ids]:
            if order.pending or not order.matches(report):
                reason = "lancement à vérifier" if order.pending else "modèle ou planète modifiés"
                self.bot.log(f"{order.name} sur {order.planet} en attente · {reason}.", "warn", event=True)
                paused += 1
                continue
            launched += await self._order(scope, data, order, report)
        remaining = sum(row.id in ids for row in data.queue)
        result = "1 lancement confirmé." if launched == 1 else f"{launched} lancements confirmés."
        if not launched:
            result = "Aucun lancement confirmé."
        if not remaining:
            return f"{result} Toutes les demandes sélectionnées ont été lancées."
        rest = "1 demande reste" if remaining == 1 else f"{remaining} demandes restent"
        check = f", dont {paused} à vérifier" if paused else ""
        return f"{result} {rest} en file{check}. Consultez le journal avant de réessayer."

    async def _order(self, scope: str, data: Orders, order: Order, report: YardReport) -> int:
        worker = self.parts if order.mode == "parts" else self.ships
        planet = order.planet
        labels = {c.id: COMPONENT_LABELS.get(PART_IDS.get(c.id), c.name) for c in report.components}
        launched = 0
        await worker._open_yard()
        await worker._select_planet(planet)
        await worker._settle(planet, worker._cards_signature)
        # Le solde enregistré protège chaque ligne contre un second achat. Le délai
        # des boucles automatiques bloquerait deux lots distincts avec la même pièce.
        for key, amount in (order.remaining or order.needs()).items():
            label = labels[key] if order.mode == "parts" else order.name
            line = {"item": label, "mode": "fixed", "amount": amount}
            check = await self._launch_check(scope, data, order, key, label)
            if not await worker._line(planet, line, check):
                continue
            if not worker._verified:
                raise GameUiError(f"lancement à vérifier pour {order.pending} sur {planet}, lot suspendu")
            data.confirm(order, key, worker._last_qty)
            self.store.save(scope, data)
            launched += 1
        await worker._remember(planet, worker._cards_signature)
        return launched

    async def _queued(self, order: Order, key: str) -> int | None:
        """La même production peut figurer dans les deux files du jeu. Ne pas les additionner."""
        try:
            planet = await asyncio.wait_for(self.ships.page.evaluate(SCAN, "queue"), timeout=3)
            if not isinstance(planet, dict) or not {"constructionQueue", "activeShipyard"}.intersection(planet):
                return None
            lines = queue_lines(planet)
        except (BrowserError, TimeoutError, GameUiError):
            return None  # Les contrôles par débit et par stock restent utilisables.
        if planet.get("name") != order.planet or planet.get("coords") != order.coords:
            raise GameUiError("la planète du chantier a changé")
        kind = "component" if order.mode == "parts" else "ship"
        amounts = [line.get("quantity") for line in lines if line.get("id") == key and line["type"] in (kind, "yard")]
        if not amounts:
            return 0
        if not all(integer(n) and n > 0 and n == amounts[0] for n in amounts):
            return None
        return int(amounts[0])

    async def _launch_check(self, scope: str, data: Orders, order: Order, key: str, label: str) -> LaunchCheck:
        """Une commande déjà en file avant le clic ne peut pas confirmer le lot en cours."""
        previous = await self._queued(order, key)

        def record(qty: int) -> None:
            if self.scope() != scope:
                raise Interrupted("changement de compte ou d’univers")
            order.pending = f"{qty} × {label}"
            self.store.save(scope, data)

        async def queued(qty: int) -> bool:
            if previous != 0 or self.scope() != scope:
                return False
            await self.ships._guard()
            return await self._queued(order, key) == qty

        return LaunchCheck(record, queued)

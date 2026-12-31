"""Choix de pilotage et objectifs ponctuels de l'instance, indépendants des listes."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import planning
from .optimisation_rules import BUILD_COST, LABELS, SCIENCE_COST, UNIT_COST
from .populations import MAX_AMOUNT

Domain = Literal["constructions", "researches", "populations"]
CATALOG = {"constructions": BUILD_COST, "researches": SCIENCE_COST, "populations": UNIT_COST}


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)


class Selection(Revision):
    enabled: bool
    domains: list[Domain] = Field(max_length=3)
    interval_minutes: int = Field(default=10, ge=1, le=1440)
    start: str = Field(default="00:00", pattern=planning.HHMM.pattern)
    end: str = Field(default="00:00", pattern=planning.HHMM.pattern)
    fleet: bool = True
    max_trips: int = Field(default=2, ge=1, le=100)

    def schedule(self) -> dict:
        slot = {"start": self.start, "end": self.end}
        return {**planning.DEFAULT_SETTINGS, "enabled": self.start != self.end,
                "days": {day: [slot] for day in planning.DAYS}}

    @model_validator(mode="after")
    def unique(self) -> Selection:
        if self.enabled and not self.domains:
            raise ValueError("Choisissez au moins un domaine.")
        if len(set(self.domains)) != len(self.domains):
            raise ValueError("Domaine répété.")
        return self


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    domain: Domain
    planet: str = Field(min_length=1, max_length=60)
    item: str
    target: int = Field(ge=1, le=MAX_AMOUNT)

    @model_validator(mode="after")
    def valid_order(self) -> Order:
        if self.item not in CATALOG[self.domain] or (self.domain != "populations" and self.target > 500):
            raise ValueError("Objectif inconnu ou niveau hors limites.")
        return self

    def current(self, inventory: dict) -> int | None:
        rows = [p for p in inventory["planets"] if p["name"] == self.planet]
        if len(rows) != 1:
            return None
        if self.domain == "researches":
            return inventory["researches"].get(self.item)
        key = "units" if self.domain == "populations" else "levels"
        return rows[0].get(key, {}).get(self.item)


class Policy(Selection):
    orders: list[Order] = Field(default_factory=list, max_length=100)
    suspended: list[Domain] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def unambiguous(self) -> Policy:
        if len({o.planet for o in self.orders}) != len(self.orders):
            raise ValueError("Un seul ordre prioritaire par planète.")
        if sum(o.domain == "researches" for o in self.orders) > 1:
            raise ValueError("Une seule recherche pour le compte.")
        return self


class OptimisationControl:
    def __init__(self, data_dir: str | None) -> None:
        self.path = Path(data_dir) / "optimisation.json" if data_dir and Path(data_dir).is_dir() else None
        self.policy = Policy(revision=0, enabled=False, domains=[])
        self.error = False
        self.deliveries: dict[str, dict] = {}
        if self.path and self.path.exists():
            try:
                self.policy = Policy.model_validate_json(self.path.read_bytes())
            except (OSError, ValueError):
                # Une liste ancienne ne doit pas prendre le relais sur un fichier endommagé.
                self.error = True

    def migrate(self, store) -> None:
        """Au premier démarrage, ne pas autoriser de nouvelles dépenses par effet de mise à jour."""
        if not self.path or not self.policy.enabled or "interval_minutes" in self.policy.model_fields_set:
            return
        stopped = [fid for fid in self.policy.domains if not store.get(fid)["enabled"]]
        try:
            self.save(suspended=stopped, fleet=False)
        except OSError:
            self.error = True

    def manages(self, domain: str) -> bool:
        return self.policy.enabled and domain in self.policy.domains

    def active(self, domain: str) -> bool:
        return self.manages(domain) and not self.error and domain not in self.policy.suspended

    def suspend(self, domain: Domain) -> None:
        """Garder la liste séparée en sommeil même lors d'un arrêt de sécurité."""
        try:
            self.save(suspended=list(dict.fromkeys([*self.policy.suspended, domain])))
        except OSError:
            self.error = True

    def priorities(self) -> dict[str, Order]:
        return {o.planet: o for o in self.policy.orders if self.active(o.domain)}

    def save(self, **changes) -> None:
        data = self.policy.model_dump() | changes
        data["revision"] = self.policy.revision + 1
        policy = Policy.model_validate(data)
        if self.path:
            self._write(policy)
        self.policy, self.error = policy, False
        self.deliveries = {k: v for k, v in self.deliveries.items() if v["shipments"]}

    def _write(self, policy: Policy) -> None:
        assert self.path is not None
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as tmp:
            try:
                tmp.write(policy.model_dump_json(indent=2).encode("utf-8"))
                tmp.flush()
                os.replace(tmp.name, self.path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)

    def complete(self, inventory: dict) -> list[Order]:
        """Seul un relevé du jeu confirme l'objectif, jamais le clic ou l'affichage du conseil."""
        done = [o for o in self.priorities().values()
                if (level := o.current(inventory)) is not None and level >= o.target]
        if done:
            self.save(orders=[o for o in self.policy.orders if o not in done])
        return done

    def describe(self, bot) -> dict:
        return {
            **self.policy.model_dump(), "error": self.error, "persistent": bool(self.path),
            "bot_on": bot.scheduler.on,
            "paused": next((bot.feature_pause(fid) for fid in self.policy.domains if self.active(fid)), None),
            "features": {fid: bot.scheduler.store.get(fid)["enabled"] for fid in CATALOG},
            "catalog": {fid: {k: LABELS[k] for k in items} for fid, items in CATALOG.items()},
        }

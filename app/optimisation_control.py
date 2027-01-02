"""Choix de pilotage et objectifs ponctuels de l'instance, indépendants des listes."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .features import FeatureStore
from .optimisation_read import Readings
from .optimisation_rules import BUILD_COST, LABELS, SCIENCE_COST, UNIT_COST
from .populations import MAX_AMOUNT

PlanetDomain = Literal["constructions", "populations"]
Domain = Literal[PlanetDomain, "researches"]
PlanetName = Annotated[str, Field(min_length=1, max_length=60)]
CATALOG = {"constructions": BUILD_COST, "researches": SCIENCE_COST, "populations": UNIT_COST}
PRIORITIES = ("constructions", "populations", "researches")


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)


class Options(Revision):
    research_planet: str = Field(default="", max_length=60)
    interval_minutes: int = Field(default=10, ge=1, le=1440)
    fleet: bool = True
    max_trips: int = Field(default=2, ge=1, le=100)


class Selection(Options):
    enabled: bool
    domains: list[Domain] = Field(max_length=3)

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
    planet: PlanetName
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
    # Sans sélection explicite, conserver le pilotage de toutes les planètes des anciennes instances.
    planet_selection: dict[PlanetDomain, Annotated[list[PlanetName], Field(min_length=1)]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def unambiguous(self) -> Policy:
        if len({o.planet for o in self.orders}) != len(self.orders):
            raise ValueError("Un seul ordre prioritaire par planète.")
        if sum(o.domain == "researches" for o in self.orders) > 1:
            raise ValueError("Une seule recherche pour le compte.")
        if self.research_planet and any(o.domain == "researches" and o.planet != self.research_planet
                                        for o in self.orders):
            raise ValueError("La recherche prioritaire doit utiliser la planète choisie.")
        return self


class OptimisationControl:
    def __init__(self, data_dir: str | None) -> None:
        self.path = Path(data_dir) / "optimisation.json" if data_dir and Path(data_dir).is_dir() else None
        self.policy = Policy(revision=0, enabled=False, domains=[])
        self.error = False
        self.readings = Readings()
        self.deliveries: dict[str, dict] = {}
        self.next_queue: dict[str, float] = {}
        self._old_hours = False
        if self.path and self.path.exists():
            try:
                data = json.loads(self.path.read_bytes())
                if isinstance(data, dict):
                    self._old_hours = "start" in data or "end" in data
                    data.pop("start", None)
                    data.pop("end", None)
                self.policy = Policy.model_validate(data)
            except (OSError, ValueError):
                # Une liste ancienne ne doit pas prendre le relais sur un fichier endommagé.
                self.error = True

    def migrate(self, store: FeatureStore) -> None:
        """Conserver les pauses et les choix existants, sans élargir le pilotage."""
        if not self.path or self.error:
            return
        domains = self.policy.domains if self.policy.enabled else []
        changes = {}
        if domains and "interval_minutes" not in self.policy.model_fields_set:
            stopped = [fid for fid in domains if not store.get(fid)["enabled"]]
            changes = {"suspended": list(dict.fromkeys([*self.policy.suspended, *stopped])), "fleet": False}
        if not (changes or self._old_hours or any(store.get(fid)["enabled"] for fid in domains)):
            return
        try:
            self.take_over(store, domains, **changes)
            self._old_hours = False
        except OSError:
            self.error = True

    def take_over(self, store: FeatureStore, selected: list[Domain], **changes) -> None:
        patches = {fid: {"enabled": False} for fid in selected}
        store.transfer(patches, lambda: self.save(**changes))

    def selection_for(self, domain: str, enabled: bool) -> dict:
        """Ne lever une suspension que sur la fonction choisie par le joueur."""
        selected = [fid for fid in CATALOG if (enabled if fid == domain else self.manages(fid))]
        suspended = [fid for fid in self.policy.suspended if fid != domain and fid in selected]
        return {"domains": selected, "enabled": bool(selected), "suspended": suspended}

    def select_planet(self, domain: PlanetDomain, planet: str, enabled: bool, names: list[str]) -> dict:
        """Un premier clic depuis les conseils ne doit autoriser que la planète choisie."""
        scopes = self.policy.planet_selection.copy()
        selected = scopes.get(domain, names) if self.active(domain) else []
        selected = [*selected, planet] if enabled else [name for name in selected if name != planet]
        if selected:
            scopes[domain] = selected
        else:
            scopes.pop(domain, None)
        return {**self.selection_for(domain, bool(selected)), "planet_selection": scopes}

    def release(self, store: FeatureStore, domain: str, patch: dict) -> None:
        """Une demande explicite de la liste séparée lui rend seulement son domaine."""
        entry = store.get(domain) | patch
        if entry["min_minutes"] is None and entry["max_minutes"] is None:
            entry["min_minutes"] = entry["max_minutes"] = self.policy.interval_minutes
        store.transfer({domain: entry}, lambda: self.save(**self.selection_for(domain, False)))

    def manages(self, domain: str) -> bool:
        return self.policy.enabled and domain in self.policy.domains

    def active(self, domain: str, planet: str | None = None) -> bool:
        if not self.manages(domain) or self.error or domain in self.policy.suspended:
            return False
        selected = self.policy.planet_selection.get(domain)
        return planet is None or selected is None or planet in selected

    def schedule(self, order: list[str]) -> list[str]:
        """Trier les seuls créneaux pilotés sans déplacer les autres fonctionnalités."""
        active = [fid for fid in PRIORITIES if fid in order and self.active(fid)]
        ordered = iter(active)
        return [next(ordered) if fid in active else fid for fid in order]

    def suspend(self, domain: Domain) -> None:
        """Garder la liste séparée en sommeil même lors d'un arrêt de sécurité."""
        try:
            self.save(suspended=list(dict.fromkeys([*self.policy.suspended, domain])))
        except OSError:
            self.error = True

    def priorities(self) -> dict[str, Order]:
        return {o.planet: o for o in self.policy.orders if self.active(o.domain, o.planet)}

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

"""Un seul carnet de commandes du chantier par compte et univers, sans reprendre les anciennes listes."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import (
    BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator,
)

from .fleet_calculator import Amount, Component, Label, Percent
from .numbers import norm
from .quantities import MAX_AMOUNT, MAX_LINES
from .quest_seen import write_json

Positive = Annotated[int, Field(strict=True, gt=0, le=MAX_AMOUNT)]
Mode = Literal["ship", "parts"]
IMAGE_FILE = r"[\w.-]+\.(?:webp|png|jpe?g|avif|gif)"
ALERYOS_IMAGE = re.compile(
    r"(?:(?:https://(?:www\.)?aleryos\.com)?/|\./)?"
    rf"(ships/(?:[\w-]+/)*{IMAGE_FILE})",
    re.ASCII | re.IGNORECASE,
)
IMGBB_IMAGE = re.compile(rf"https://i\.ibb\.co/([\w-]+/{IMAGE_FILE})", re.ASCII | re.IGNORECASE)


class YardModel(Component):
    hull: Label
    role: str = ""
    imageUrl: str | None = None
    crew: dict[Label, Amount] | None = None
    parts: dict[Label, Positive] = Field(min_length=1)

    @field_validator("imageUrl", mode="before")
    @classmethod
    def public_image(cls, value: object) -> str | None:
        """Accepte le catalogue Aleryos et les liens directs ImgBB, même à la relecture du disque."""
        if not isinstance(value, str) or len(value) > 2048:
            return None
        path = value.strip().partition("?")[0].partition("#")[0]
        if match := ALERYOS_IMAGE.fullmatch(path):
            return "https://aleryos.com/" + match[1]
        if match := IMGBB_IMAGE.fullmatch(path):
            return "https://i.ibb.co/" + match[1]
        return None


class YardPlanet(BaseModel):
    name: Label
    coords: str = Field(pattern=r"^[A-Z]\d{2} \d{2} \d{2}$")
    localPct: Percent
    dock: dict[Label, Amount]
    staff: dict[Label, Amount | None]

    @field_validator("staff", "dock", mode="before")
    @classmethod
    def whole_units(cls, values: object, info: ValidationInfo) -> object:
        # Seul le relevé du jeu peut contenir des fractions. Les fichiers restent stricts.
        if not (info.context or {}).get("scan") or not isinstance(values, dict):
            return values
        # Le personnel en cours de formation ne peut pas embarquer. Un vaisseau doit
        # être entier, sinon on sous-estimerait l'équipage déjà mobilisé à quai.
        counts = values.copy()
        for key, value in values.items():
            if not isinstance(value, float) or not 0 <= value <= 2**53 - 1:
                continue
            if info.field_name == "staff" or value.is_integer():
                counts[key] = int(value)
        return counts


class YardReport(BaseModel):
    active: Label
    globalPct: Percent
    models: list[YardModel]
    components: list[Component]
    planets: list[YardPlanet] = Field(min_length=1)
    scanned_at: float = Field(default_factory=time.time)

    @model_validator(mode="after")
    def check_catalog(self) -> YardReport:
        for entries in (self.models, self.components, self.planets):
            names = {norm(row.name) for row in entries}
            if "" in names or len(names) != len(entries):
                raise ValueError("nom absent ou ambigu")
        if len({p.coords for p in self.planets}) != len(self.planets) or not self.planet(self.active):
            raise ValueError("planète ambiguë")
        ids = {c.id for c in self.components}
        if len(ids) != len(self.components) or len({m.id for m in self.models}) != len(self.models):
            raise ValueError("identifiant ambigu")
        for model in self.models:
            if model.hull not in model.parts or not ids.issuperset(model.parts):
                raise ValueError("composition incomplète")
        return self

    def planet(self, name: str) -> YardPlanet | None:
        return next((p for p in self.planets if p.name == name), None)

    def design(self, key: str) -> YardModel | None:
        return next((m for m in self.models if m.id == key), None)


class RequestLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    planet: Label
    model: Label
    mode: Mode
    qty: Positive


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: Amount


class Launch(Revision):
    ids: list[Label] = Field(min_length=1, max_length=MAX_LINES)


class AssemblyChange(Revision):
    id: Label
    qty: Positive | None  # Suppression uniquement sur demande explicite (null).


class Change(Revision):
    id: Label | None = None
    line: RequestLine | None = None  # absence de ligne = retrait de l'identifiant indiqué


class ShipLot(BaseModel):
    """Conserver le modèle commandé même si sa fiche ou sa planète change dans le jeu."""
    model_config = ConfigDict(extra="forbid")
    id: Label = Field(default_factory=lambda: uuid4().hex)
    planet: Label
    coords: Label
    model: Label
    name: Label
    recipe: dict[Label, Positive]
    qty: Positive

    def matches(self, report: YardReport) -> bool:
        planet, model = report.planet(self.planet), report.design(self.model)
        return bool(planet and planet.coords == self.coords and model and model.name == self.name
                    and model.parts == self.recipe)

    def same_design(self, other: ShipLot) -> bool:
        return (self.planet == other.planet and self.coords == other.coords and self.model == other.model
                and self.name == other.name and self.recipe == other.recipe)


class Order(ShipLot):
    mode: Mode
    remaining: dict[Label, Positive] = Field(default_factory=dict)
    pending: str = ""

    @model_validator(mode="before")
    @classmethod
    def once_only(cls, raw: object) -> object:
        # Les anciens fichiers contiennent une fréquence. On conserve le solde, jamais la répétition.
        if isinstance(raw, dict) and isinstance(raw.get("repeat"), bool):
            return {k: v for k, v in raw.items() if k != "repeat"}
        return raw

    def needs(self) -> dict[str, int]:
        if self.mode == "ship":
            return {self.model: self.qty}
        return {key: count * self.qty for key, count in self.recipe.items()}

    def complete_sets(self, balance: dict[str, int]) -> int:
        """Nombre de vaisseaux dont toutes les pièces ont un lancement confirmé."""
        return min((count * self.qty - balance.get(key, 0)) // count for key, count in self.recipe.items())

    @model_validator(mode="after")
    def valid_balance(self) -> Order:
        needs = self.needs()
        if not needs or max(needs.values()) > MAX_AMOUNT:
            raise ValueError("Quantité de composants hors limites.")
        if any(qty > needs.get(key, 0) for key, qty in self.remaining.items()):
            raise ValueError("Solde étranger au lot ou supérieur à la demande.")
        return self

    @classmethod
    def create(cls, line: RequestLine, report: YardReport, uid: str | None) -> Order:
        planet, model = report.planet(line.planet), report.design(line.model)
        if not planet or not model:
            raise ValueError("Planète ou modèle inconnu. Relancez le scan.")
        if line.mode == "parts" and max(model.parts.values()) * line.qty > MAX_AMOUNT:
            raise ValueError("Une quantité de composants dépasse la limite. Réduisez le lot.")
        return cls(**line.model_dump(), name=model.name, coords=planet.coords,
                   recipe=model.parts, id=uid or uuid4().hex)


class Orders(BaseModel):
    revision: Amount = 0
    report: YardReport | None = None
    queue: list[Order] = Field(default_factory=list, max_length=MAX_LINES)
    assemblies: list[ShipLot] = Field(default_factory=list)

    @model_validator(mode="after")
    def recover_partial_orders(self) -> Orders:
        # Un ancien solde permet de retrouver les jeux de pièces déjà lancés. Une liste
        # vide enregistrée depuis peut résulter d'un retrait volontaire de l'utilisateur.
        if "assemblies" not in self.model_fields_set:
            for order in self.queue:
                if order.mode == "parts" and order.remaining:
                    self._credit(order, order.complete_sets(order.remaining))
        return self

    def _credit(self, order: Order, qty: int) -> None:
        if not qty:
            return
        for row in self.assemblies:
            if row.same_design(order) and row.qty + qty <= MAX_AMOUNT:
                row.qty += qty
                return
        self.assemblies.append(ShipLot(planet=order.planet, coords=order.coords, model=order.model,
                                      name=order.name, recipe=order.recipe, qty=qty))

    def confirm(self, order: Order, key: str, qty: int) -> None:
        """Enregistrer ensemble le solde et les nouveaux vaisseaux, même après une correction manuelle."""
        before = order.remaining or order.needs()
        if not 0 < qty <= before.get(key, 0):
            raise ValueError("Quantité lancée incohérente. Vérifiez le chantier.")
        after = before.copy()
        after[key] -= qty
        if not after[key]:
            del after[key]
        if order.mode == "parts":
            self._credit(order, order.complete_sets(after) - order.complete_sets(before))
        order.pending = ""
        order.remaining = after
        if not after:
            self.queue.remove(order)

    def check_revision(self, revision: int) -> None:
        if self.revision != revision:
            raise ValueError("Le chantier a changé. Vérifiez les quantités avant de réessayer.")

    def change(self, change: Change | AssemblyChange) -> None:
        self.check_revision(change.revision)
        if isinstance(change, AssemblyChange):
            row = next((row for row in self.assemblies if row.id == change.id), None)
            if not row:
                raise ValueError("Ce modèle ne figure plus dans le suivi.")
            if change.qty is None:
                self.assemblies.remove(row)
            else:
                row.qty = change.qty
            return
        index = next((i for i, row in enumerate(self.queue) if row.id == change.id), None)
        if change.id is not None and index is None:
            raise ValueError("Cette demande n’existe plus.")
        if not change.line:
            if index is None:
                raise ValueError("Indiquez la demande à retirer.")
            self.queue.pop(index)
            return
        if not self.report:
            raise ValueError("Scannez les modèles avant la première commande.")
        order = Order.create(change.line, self.report, change.id)
        if index is None:
            if len(self.queue) >= MAX_LINES:
                raise ValueError("La file est pleine.")
            self.queue.append(order)
        elif self.queue[index].pending or self.queue[index].remaining:
            raise ValueError("Ce lot est entamé. Retirez le solde avant de créer une autre demande.")
        else:
            self.queue[index] = order


class WorkshopStore:
    """L'état avant clic reste sur disque tant que le lancement n'est pas constaté."""

    def __init__(self, data_dir: str | None) -> None:
        self.folder = Path(data_dir) if data_dir else None
        self._scope: str | None = None
        self._orders = Orders()
        self._path: Path | None = None

    def read(self, scope: str) -> Orders:
        if self._scope != scope:
            data = Orders()
            file_id = hashlib.sha256(scope.encode()).hexdigest()[:20]
            path = self.folder / f"shipbuilding-{file_id}.json" if self.folder and scope else None
            try:
                if path:
                    data = Orders.model_validate_json(path.read_bytes())
            except FileNotFoundError:
                pass
            except (OSError, ValidationError) as exc:
                raise OSError("Impossible de lire la file du chantier. Le fichier a été conservé.") from exc
            self._orders, self._scope, self._path = data, scope, path
        return self._orders.model_copy(deep=True)

    def save(self, scope: str, data: Orders) -> None:
        if self._scope != scope or data.revision != self._orders.revision:
            raise ValueError("La session ou la file a changé. Relancez le scan.")
        data.revision += 1
        if self._path and write_json(self._path, data.model_dump()):
            raise OSError("Enregistrement du chantier impossible. Vérifiez le stockage de l’instance.")
        self._orders = data.model_copy(deep=True)

    @property
    def persistent(self) -> bool:
        return self._path is not None

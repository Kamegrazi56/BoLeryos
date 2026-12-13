"""Appareils spécialisés (page « Appareils spécialisés » du jeu) : catalogue et passage de production.

Relevé sur le vrai jeu (Kael, 03/12/2026) : une carte par appareil dans `[data-testid="special-unit-grid"]` (titre h3, champ
`Quantité pour <nom>`, bouton MAX `Quantité maximale pour <nom>` et bouton `Lancer <nom>`). Les cartes sans champ de quantité
(Résonateur de Trame, Foreuse orbitale tant que « Forage orbital » n'est pas au niveau 1) ne se produisent pas : le bot les ignore.
Même moteur que les Composants (voir `quantity_pass.py`) : quantité à produire (une fois ou à chaque passage) ou effectif minimum à
atteindre sur chaque planète (ce minimum reste réglé : le bot complète ce qui manque à chaque passage, GRAZI-269). Les réglages sont dans `<data_dir>/devices.json`, les effectifs relevés dans `<data_dir>/device_counts.json`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .numbers import norm
from .quantities import LineSpec
from .recruiter import MARK_POP_JS, read_cards_js
from .shipyard import ComponentPass

GROUP = "Appareils spécialisés"
COUNTS_FILE = "device_counts.json"


@dataclass(frozen=True)
class Device:
    id: str
    label: str  # nom affiché par le jeu
    group: str = GROUP


DEVICES: tuple[Device, ...] = (
    Device("sonde-spatiale", "Sonde Spatiale"),
    Device("drone-terrestre", "Drone Terrestre"),
    Device("petit-transporteur", "Petit Transporteur"),
    Device("grand-transporteur", "Grand Transporteur"),
    Device("recycleur-i", "Recycleur I"),
    Device("recycleur-ii", "Recycleur II"),
    Device("foreuse-orbitale", "Foreuse orbitale"),
)
DEVICE_LABELS = {d.id: d.label for d in DEVICES}
DEVICE_IDS = {norm(d.label): d.id for d in DEVICES}
SPEC = LineSpec("devices.json", "appareil", frozenset(DEVICE_LABELS), keep_targets=True)  # GRAZI-269 : le minimum reste en place


class DevicePass(ComponentPass):
    """Appareils spé : produit des appareils spécialisés avec des ressources (bouton « Lancer »), sur chaque planète."""

    feature_id = "devices"
    title = "Appareils spé"
    tab = ""  # la page n'a pas d'onglets
    page_path = "specialized"
    read_js = read_cards_js("lancer", needs_enabled_go=False)  # « Lancer » est grisé tant que la quantité est vide
    mark_js = MARK_POP_JS
    go_name = re.compile(r"^Lancer\b", re.I)
    ids = DEVICE_IDS
    where = "la page Appareils spécialisés"
    noun = "appareils spécialisés"

    def __init__(self, bot, store, counts=None) -> None:
        super().__init__(bot, store, counts, DEVICE_LABELS)

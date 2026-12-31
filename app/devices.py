"""Appareils spécialisés (page « Appareils spécialisés » du jeu) : catalogue et passage de production.

Relevé sur le vrai jeu (Kael, 03/12/2026) : une carte par appareil dans `[data-testid="special-unit-grid"]` (titre h3, champ
`Quantité pour <nom>`, bouton MAX `Quantité maximale pour <nom>` et bouton `Lancer <nom>`). Les cartes sans champ de quantité
(Résonateur de Trame, Foreuse orbitale tant que « Forage orbital » n'est pas au niveau 1) ne se produisent pas : le bot les ignore.
Même moteur que les Composants (voir `quantity_pass.py`) : quantité à produire (une fois ou à chaque passage) ou effectif minimum à
atteindre sur chaque planète (ce minimum reste réglé : le bot complète ce qui manque à chaque passage, GRAZI-269). Les réglages sont dans `<data_dir>/devices.json`, les effectifs relevés dans `<data_dir>/device_counts.json`.

Minimum (GRAZI-294) : le stock de la carte ne compte que les appareils présents sur la planète. Le bot y ajoute la file de
production de la page (liste « Appareils spécialisés » au-dessus des cartes, une ligne par lot : nom puis « xN » ; vue sur Kael le
06/12 et dans le code public du jeu le 18/12) et les appareils partis en exploration (`units_away.py`). Sans eux, il relançait une
production déjà en cours (après un redémarrage) et reconstruisait les Grands Transporteurs partis explorer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .numbers import norm
from .quantities import LineSpec
from .planets import GameUiError
from .recruiter import MARK_POP_JS, PopCard, read_cards_js
from .shipyard import ComponentPass
from .units_away import describe_away, read_away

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
    Device("navette-de-forage", "Navette de forage"),
)
DEVICE_LABELS = {d.id: d.label for d in DEVICES}
DEVICE_IDS = {norm(d.label): d.id for d in DEVICES}
# File de production de la page : `[role=list][aria-label="Appareils spécialisés"]`, une ligne `[role=listitem]` par lot, dont
# les textes sont « Construction », le nom de l'appareil, « xN » puis la durée. {nom: quantité}, lots d'un même appareil additionnés.
QUEUE_JS = """() => {
  const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
  const queue = {};
  for (const list of document.querySelectorAll('[role="list"][aria-label="Appareils spécialisés"]')) {
    for (const item of list.querySelectorAll('[role="listitem"]')) {
      const ls = [...item.querySelectorAll('*')].filter((e) => e.children.length === 0 && text(e)).map(text);
      ls.forEach((t, i) => {
        const m = /^x(\\d+)$/i.exec(t);
        if (m && i > 0) queue[ls[i - 1]] = (queue[ls[i - 1]] || 0) + parseInt(m[1], 10);
      });
    }
  }
  return queue;
}"""
READ_DEVICES_JS = "() => { const r = (" + read_cards_js("lancer", needs_enabled_go=False) + ")(); r.queue = (" + QUEUE_JS + ")(); return r; }"

SPEC = LineSpec("devices.json", "appareil", frozenset(DEVICE_LABELS), keep_targets=True)  # GRAZI-269 : le minimum reste en place


class DevicePass(ComponentPass):
    """Appareils spé : produit des appareils spécialisés avec des ressources (bouton « Lancer »), sur chaque planète."""

    feature_id = "devices"
    title = "Appareils spé"
    tab = ""  # la page n'a pas d'onglets
    page_path = "specialized"
    read_js = READ_DEVICES_JS  # « Lancer » est grisé tant que la quantité est vide ; file de production comprise
    mark_js = MARK_POP_JS
    go_name = re.compile(r"^Lancer\b", re.I)
    ids = DEVICE_IDS
    where = "la page Appareils spécialisés"
    noun = "appareils spécialisés"

    def __init__(self, bot, store, counts=None) -> None:
        super().__init__(bot, store, counts, DEVICE_LABELS)
        self._away: dict[tuple[str, str], int] | None = {}  # (planète, nom normalisé) → partis en exploration ; None : illisible

    async def _prepare(self, visits: dict[str, list[dict]]) -> None:
        if any(line["mode"] == "target" for lines in visits.values() for line in lines):
            await self._read_away()

    async def _read_away(self) -> None:
        """Relève les appareils partis en exploration avant de compléter un minimum. Échec : les minimums attendent ce passage."""
        settings = self.bot.explorations.get()
        try:
            self._away, unknown = await read_away(self, settings.get("method") or "PILLARS", set(self._planets()))
        except GameUiError as exc:
            self._away = None
            self.bot.log(f"{self.title} : {exc} ; les quantités minimum attendent le prochain passage (rien n'est lancé pour elles).", "warn", event=True)
            return
        labels = {norm(d.label): d.label for d in DEVICES}
        if seen := describe_away(self._away, labels):
            self.bot.log(f"{self.title} : partis en exploration, comptés dans les minimums : {seen}.", event=True)
        if unknown:
            self.bot.log(f"{self.title} : {unknown} exploration(s) en cours dont la planète de départ est inconnue : "
                         "leurs appareils ne sont pas comptés.", "warn", event=True)

    def _have(self, planet: str, item: str, card: PopCard) -> int:
        away = (self._away or {}).get((planet, norm(DEVICE_LABELS.get(item, item))), 0)
        return super()._have(planet, item, card) + away

    async def _line(self, planet: str, line: dict) -> str | None:
        if line["mode"] == "target" and self._away is None:
            return None  # explorations illisibles : on ne complète pas un minimum à l'aveugle (déjà signalé au journal)
        return await super()._line(planet, line)

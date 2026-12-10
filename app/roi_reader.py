"""Relevé des coûts pour le ROI : ouvre Industrie sur chaque planète et lit la carte des trois bâtiments producteurs.

Lecture seule : le bot change de planète (comme pour tout passage) mais ne clique jamais sur « Améliorer ». La carte est lue même
quand le bouton est remplacé par « File pleine » : le coût reste affiché (relevé du 06/12). Le dernier relevé est gardé dans
`<data_dir>/construction_roi.json` ; le tableau du ROI est calculé à partir de lui (roi.py).
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path

from .builder import ConstructionPass
from .constructions import BUILDINGS
from .durations import parse_duration
from .numbers import norm, parse_amount
from .planets import GameUiError, Interrupted
from .roi import PRODUCERS

FILE_NAME = "construction_roi.json"
RESOURCES = {"Fer": "fer", "Cristal": "cristal", "Éther": "ether"}
_LABELS = {b.id: b.label for b in BUILDINGS}
PRODUCER_BY_NAME = {norm(_LABELS[p.building]): p.building for p in PRODUCERS}  # titre de la carte → identifiant du bâtiment

# Cartes des bâtiments voulus (titre h3), avec ou sans bouton « Améliorer » : niveau, niveaux déjà en file (« +1 »), coûts, durée.
READ_ROI_CARDS_JS = r"""
(wanted) => {
  const text = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\s+/g, ' ').trim();
  const out = [];
  for (const h of document.querySelectorAll('h3')) {
    if (!wanted.includes(norm(text(h)))) continue;
    // La carte entière : le plus grand bloc qui ne contient que ce titre (le bouton est « Améliorer » ou « File pleine »).
    let card = h;
    while (card.parentElement && card.parentElement.querySelectorAll('h3').length === 1) card = card.parentElement;
    const leaves = [...card.querySelectorAll('*')].filter((e) => e.children.length === 0 && text(e) !== '').map(text);
    const at = leaves.indexOf(text(h));
    // Vrai jeu : le niveau précède le titre, et « +N » (niveaux déjà en file) s'intercale entre les deux.
    let before = at - 1;
    const pending = before >= 0 && /^\+\d+$/.test(leaves[before]) ? Number(leaves[before--].slice(1)) : 0;
    const level = before >= 0 && /^\d+$/.test(leaves[before]) ? Number(leaves[before]) : null;
    const costs = {};
    let duration = '';
    for (let i = at + 1; i < leaves.length - 1 && !duration; i++) {
      if (['Fer', 'Cristal', 'Éther'].includes(leaves[i])) {
        let j = i + 1;  // vrai jeu : « Ressources insuffisantes » s'intercale avant la valeur de la ressource qui manque
        while (j < leaves.length - 1 && /insuffisant/i.test(leaves[j])) j++;
        costs[leaves[i]] = leaves[j];
      } else if (leaves[i].toLowerCase() === 'durée') duration = leaves[i + 1];
    }
    out.push({ name: text(h), level, pending, costs, duration });
  }
  return out;
}
"""


def _empty() -> dict:
    return {"planets": {}, "read_at": None, "error": ""}


def _amount(raw: str | None) -> float | None:
    try:
        return parse_amount(raw) if raw else None
    except ValueError:
        return None


def parse_cards(raw: list[dict]) -> dict[str, dict]:
    """Cartes lues dans la page → {identifiant du bâtiment: {level, pending, costs, duration_s}}."""
    cards: dict[str, dict] = {}
    for item in raw:
        building = PRODUCER_BY_NAME.get(norm(item["name"]))
        if building is None:
            continue
        costs = {RESOURCES[k]: _amount(v) for k, v in item["costs"].items() if k in RESOURCES}
        cards[building] = {"level": item["level"], "pending": item["pending"], "costs": costs, "duration_s": parse_duration(item["duration"])}
    return cards


class RoiStore:
    """Dernier relevé des coûts (gardé sur disque : il survit au redémarrage du conteneur)."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._data = _empty()
        if self._path is not None and self._path.exists():
            try:
                saved = json.loads(self._path.read_text(encoding="utf8"))
                if isinstance(saved, dict) and isinstance(saved.get("planets"), dict):
                    self._data = {**_empty(), "planets": saved["planets"], "read_at": saved.get("read_at")}
            except (OSError, ValueError):
                self._data = _empty()  # fichier illisible : tableau vide, à relever

    def get(self) -> dict:
        return copy.deepcopy(self._data)

    def set(self, planets: dict[str, dict]) -> None:
        self._data = {"planets": copy.deepcopy(planets), "read_at": time.time(), "error": ""}
        self._save()

    def set_error(self, message: str) -> None:
        """Le relevé a échoué : le tableau d'avant reste affiché, avec la raison."""
        self._data = {**self._data, "error": message}

    def _save(self) -> None:
        if not self._path:
            return
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".roi-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({k: self._data[k] for k in ("planets", "read_at")}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass  # l'enregistrement est facultatif : le bot continue en mémoire


class RoiReader(ConstructionPass):
    """Visite chaque planète (page Industrie) et note le coût du prochain niveau des trois producteurs."""

    def __init__(self, bot, store: RoiStore) -> None:
        super().__init__(bot)
        self.store = store
        self.reading = False

    def _planet_names(self) -> list[str]:
        inventory = [p["name"] for p in self.bot.inventory.get()["planets"]]
        return inventory or self._targets({"planets": []})

    async def _read_planet(self, planet: str) -> dict[str, dict]:
        await self._open_page("Industrie")
        await self._select_planet(planet)
        await self._settle(planet)
        cards = parse_cards(await self.page.evaluate(READ_ROI_CARDS_JS, list(PRODUCER_BY_NAME)))
        await self._remember(planet)
        return cards

    async def scan(self) -> dict[str, dict]:
        """{planète: cartes}. Lève GameUiError (page inattendue) ou Interrupted (contrôle manuel…)."""
        names = self._planet_names()
        if not names:
            raise GameUiError("aucune planète connue : lancez un scan des planètes (Réglages › Compte et univers)")
        found: dict[str, dict] = {}
        for planet in names:
            cards = await self._read_planet(planet)
            if cards:
                found[planet] = cards
        return found

    async def refresh(self) -> dict:
        """Relevé à la demande. Ne lève jamais : l'échec est dans `error`."""
        if self.reading:
            return self.store.get()
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            self.store.set_error(reason[0].upper() + reason[1:])
            return self.store.get()
        self.reading = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                self.store.set(await self.scan())
                self.bot.log(f"Coûts relevés pour le ROI : {len(self.store.get()['planets'])} planète(s).", event=True)
        except Interrupted as exc:
            self.store.set_error(f"Relevé impossible : {exc}")
        except Exception as exc:  # noqa: BLE001 - GameUiError, mais aussi erreur Playwright : jamais fatal pour le bot
            reason = str(exc) or type(exc).__name__
            self.store.set_error(f"Relevé impossible : {reason}")
            self.bot.log(f"ROI : relevé des coûts impossible ({reason}).", "warn", event=True)
        finally:
            self.reading = False
        return self.store.get()

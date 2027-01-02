"""Fouilles : relevé du jour (sites libres les plus proches, nombre de Fouilles possibles) et lancements, Fouille par Fouille.

Relevé sur le vrai jeu (2026-11-07, Fouille Egide → M58 80 21, 1 Scientifique, 3 h) :
  - carte : les emplacements libres arrivent dans la fenêtre visible (`/map/continuous/window`) avec `kind` FREE_SLOT et la
    capacité EXCAVATION, avec leur position réelle ; dans la liste « Ensemble » : « Planètes libres <adresse> » (Coloniser / Fouille) ;
  - Opérations › Piliers › Fouille : clic sur « Lancer la fouille » → aucun message, « Fouilles actives » et « Missions actives »
    +1 ; la Fouille apparaît dans « Missions en cours » : « Fouille · 3 heures · 0 résultat · Active : 19:08 · 02:57:37 ·
    Origine 6-79-Egide · Destination Arsenal orbital scellé · M58 80 21 ».
Le bot ne touche JAMAIS à « Mobilisation générale », « Activer le champ de force » ni « Désactiver les piliers ».
"""

from __future__ import annotations

import asyncio
import math
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from . import builder, human, planning
from .builder import UNCONFIRMED_LIMIT
from .excavation_event_pass import ExcavationEventMixin
from .excavation_sync import DEFER, GO, decide, late_mira, measure_cut, new_cycle, next_wake, serving_order, site_reserve
from .excavations import DURATIONS, SITES_KEPT, describe, slots
from .diagnostics import launch_reason
from .explorer import LAUNCH_STATE_JS, CLEAR_MARK_JS, MARK_TARGET_JS, TARGET_ATTRIBUTE, ExplorationPass, describe_view, formula_distance
from .long_excavation import longer_duration
from .planets import GameUiError, Interrupted

EXCAVATION_PATH = "operations?method=PILLARS&mission=EXCAVATION"
PAGE_WAIT_SECONDS = 10.0
LAUNCH_NAME = re.compile(r"^Lancer la fouille", re.I)
HERO_ATTRIBUTE = "data-bot-hero"

_PRELUDE_JS = """
const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
const own = (el) => [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').replace(/\\s+/g, ' ').trim();
const ADDRESS = /[A-Z]\\d{2} \\d{2} \\d{2}/;
const visible = (el) => el.getClientRects().length > 0;  // la page garde les formulaires des autres missions, cachés
"""

COUNTERS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const out = {};
  for (const [key, label] of [['excavations', 'fouilles actives'], ['missions', 'missions actives']]) {
    const leaf = [...document.querySelectorAll('main *')].find((e) => e.children.length === 0 && visible(e) && text(e).toLowerCase().startsWith(label));
    let box = leaf;
    while (box && !/\\d+\\s*\\/\\s*\\d+/.test(text(box))) box = box.parentElement;
    const tail = box ? text(box).slice(Math.max(0, text(box).toLowerCase().indexOf(label))) : '';
    const m = /(\\d+)\\s*\\/\\s*(\\d+)/.exec(tail);
    out[key] = m ? [Number(m[1]), Number(m[2])] : null;
  }
  return out;
}"""
)

# Cartes de « Missions en cours » d'un type donné (« Fouille », « Piratage ») : origine, site, durée, temps restant (secondes).
MISSIONS_JS = (
    "(kind) => {"
    + _PRELUDE_JS
    + """
  const out = [];
  const seen = new Set();
  for (const e of document.querySelectorAll('main *')) {
    if (own(e).toLowerCase() !== kind.toLowerCase() || e.closest('button') || !visible(e)) continue;
    let box = e;
    while (box && !(/Origine/.test(text(box)) && /Destination/.test(text(box)))) box = box.parentElement;
    if (!box || seen.has(box)) continue;
    seen.add(box);
    const leaves = [...box.querySelectorAll('*')].map(own).filter(Boolean);
    const at = (label) => leaves.findIndex((t) => t.replace(/\\s*:$/, '') === label);
    const o = at('Origine'), d = at('Destination');
    const after = d >= 0 ? leaves.slice(d + 1) : [];
    const address = after.map((t) => ADDRESS.exec(t)).find(Boolean);
    const hours = leaves.map((t) => /(\\d+)\\s*heures?/i.exec(t)).find(Boolean);
    const clock = leaves.map((t) => /^(?:(\\d+)\\s*j\\s*)?(\\d+):(\\d{2}):(\\d{2})$/.exec(t)).find(Boolean);
    out.push({
      origin: o >= 0 ? (leaves[o + 1] || '') : '',
      site: address ? address[0] : '',
      name: after.length && !ADDRESS.test(after[0]) ? after[0] : '',
      duration: hours ? Number(hours[1]) : null,
      left: clock ? (Number(clock[1] || 0) * 86400 + Number(clock[2]) * 3600 + Number(clock[3]) * 60 + Number(clock[4])) : null,
    });
  }
  return out;
}"""
)

# La page a reçu ses données : « Missions en cours » montre des cartes ou « Aucune mission disponible » (vrai jeu : ~1,5 s
# après l'ouverture ; avant, les stocks, Naël et les missions affichent des valeurs provisoires).
MISSIONS_READY_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const head = [...document.querySelectorAll('main *')].find((e) => own(e) === 'Missions en cours' && visible(e));
  let box = head;
  while (box && box.parentElement && text(box) === text(head)) box = box.parentElement;
  return !!box && (/Aucune mission/i.test(text(box)) || (/Origine/.test(text(box)) && /Destination/.test(text(box))));
}"""
)

READY_SECONDS = 4.0  # attente d'un bouton ou d'un état qui se met à jour après le chargement des données
STABLE_SECONDS = 6.0  # attente de deux lectures identiques et cohérentes de « Missions en cours »
STABLE_POLL_SECONDS = 0.75


async def stable_read(read, consistent, seconds: float = STABLE_SECONDS):
    """Relit jusqu'à deux lectures identiques et cohérentes (vu sur le vrai jeu : « Aucune mission disponible » s'affiche
    un instant avant les vraies missions). Renvoie (lecture, cohérente)."""
    end = time.monotonic() + seconds
    last = None
    while True:
        value = await read()
        ok = consistent(value)
        if ok and value == last:
            return value, True
        if time.monotonic() >= end:
            return value, ok
        last = value
        await asyncio.sleep(STABLE_POLL_SECONDS)


async def wait_missions_loaded(page, seconds: float = PAGE_WAIT_SECONDS) -> None:
    """Attend que la page Opérations ait reçu ses données (« Missions en cours » rempli), puis une courte pause."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if await page.evaluate(MISSIONS_READY_JS):
            await asyncio.sleep(0.5)
            return
        await asyncio.sleep(0.25)
    raise GameUiError("la liste « Missions en cours » ne se charge pas")


async def wait_enabled(locator, seconds: float = READY_SECONDS) -> bool:
    end = time.monotonic() + seconds
    while True:
        if await locator.count() and await locator.first.is_enabled():
            return True
        if time.monotonic() >= end:
            return False
        await asyncio.sleep(0.25)


# Héros : marque la ligne « Mira Venn » si elle est disponible. Réponses : checked, marked, busy, absent.
MARK_MIRA_JS = (
    "(attribute) => {"
    + _PRELUDE_JS
    + """
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const radio of document.querySelectorAll('main input[type=radio]')) {
    if (!visible(radio.closest('label') || radio.parentElement || radio)) continue;
    let box = radio;
    while (box && !/Mira Venn/.test(text(box))) {
      box = box.parentElement;
      if (box && box.querySelectorAll('input[type=radio]').length > 1) { box = null; break; }
    }
    if (!box) continue;
    if (!/Disponible/i.test(text(box))) return 'busy';
    if (radio.checked) return 'checked';
    box.setAttribute(attribute, '1');
    return 'marked';
  }
  return 'absent';
}"""
)

MIRA_CHECKED_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  return [...document.querySelectorAll('main input[type=radio]')].some((radio) => {
    let box = radio;
    while (box && !/Mira Venn/.test(text(box)) && box.querySelectorAll('input[type=radio]').length <= 1) box = box.parentElement;
    return !!box && /Mira Venn/.test(text(box)) && box.querySelectorAll('input[type=radio]').length <= 1 && radio.checked;
  });
}"""
)

# Secours : lignes « Planètes libres <adresse> » de l'onglet Ensemble qui proposent la Fouille.
FREE_ROWS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const out = [];
  for (const row of document.querySelectorAll('.continuous-inspector__list-row')) {
    if (!/^Planètes? libres?/i.test(text(row)) || !row.querySelector('button[aria-label="Fouille"]')) continue;
    const m = ADDRESS.exec(text(row));
    if (m && !out.includes(m[0])) out.push(m[0]);
  }
  return out;
}"""
)


# Valeur affichée après le libellé « RT requis » (vrai jeu, 2026-11-22 : « — » tant qu'aucune équipe n'est saisie, puis « 0,077 RT »).
RT_REQUIRED_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const leaves = [...document.querySelectorAll('main *')].filter((e) => e.children.length === 0 && visible(e) && text(e));
  const i = leaves.findIndex((e) => /^RT requis$/i.test(text(e)));
  return i >= 0 && leaves[i + 1] ? text(leaves[i + 1]) : '';
}"""
)


def parse_rt(raw: str) -> float | None:
    """Coût en RT lu sur la page (vrai jeu, 2026-11-22 : « 0,077 RT » ; milliers par espace). Virgule ou point décimal, suffixe
    « RT » accepté. None si ce n'est pas un nombre sûr (« — », vide, texte, « 1.234 » ambigu) : le garde-fou ne devine jamais."""
    text = re.sub(r"[\s\u00a0\u202f]", "", raw or "")
    text = re.sub(r"RT$", "", text, flags=re.IGNORECASE)
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+", text):  # « 1.234,5 » : points de milliers, virgule décimale
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d+,\d+", text):
        text = text.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        return None  # « 1.234 » : milliers ou décimales ? on ne devine pas
    elif not re.fullmatch(r"\d+(\.\d+)?", text):
        return None
    return float(text)


def nearest_sites(objects: list, planet_address: str | None, bounds, limit: int = SITES_KEPT) -> list[dict]:
    """Emplacements libres où la Fouille est possible, du plus proche au plus lointain (positions réelles de la carte)."""
    sites = [o for o in objects if isinstance(o, dict) and o.get("kind") == "FREE_SLOT" and o.get("address")
             and "EXCAVATION" in (o.get("capabilities") or []) and isinstance(o.get("positionMilli"), list) and len(o["positionMilli"]) == 2]
    if not sites:
        return []
    own = next((o for o in objects if isinstance(o, dict) and planet_address and o.get("address") == planet_address
                and isinstance(o.get("positionMilli"), list) and len(o["positionMilli"]) == 2), None)
    if own is not None:
        px, py = own["positionMilli"][0] / 1000, own["positionMilli"][1] / 1000
    elif isinstance(bounds, list) and len(bounds) == 2:  # la fenêtre est centrée sur la planète
        px, py = (bounds[0][0] + bounds[1][0]) / 2000, (bounds[0][1] + bounds[1][1]) / 2000
    else:
        return []

    def distance(o: dict) -> float:
        return math.hypot(o["positionMilli"][0] / 1000 - px, o["positionMilli"][1] / 1000 - py)

    ranked = sorted(sites, key=distance)[:limit]
    return [{"address": o["address"], "distance": round(distance(o), 1), "source": "carte"} for o in ranked]


def draw_delay(settings: dict) -> float:
    """Délai avant relance, en secondes, tiré au hasard entre le minimum et le maximum choisis par le joueur."""
    return random.uniform(settings["delay_min"], settings["delay_max"]) * 60


def _event_tracking(entry: dict, left: float | None, now: float) -> dict:
    """Une autre place peut provoquer une lecture avant le retour. Conserver alors la marge déjà tirée."""
    due = entry.get("return_at", entry["end"])
    end = now + left if left is not None else entry["end"]
    if due <= now:
        end = max(now, end)
        ready = end + random.uniform(5, 10)
    else:
        ready = end + (due - entry["end"])
    return {**entry, "end": end, "ready": ready, "return_at": ready}


def _sync_entry(entry: dict, mission: dict | None, now: float, complete: bool, by_return: bool) -> dict | None:
    """Ne libérer une place que sur une liste complète et après la marge éventuelle."""
    left = mission["left"] if mission is not None else None
    if by_return and entry.get("slot") is not None:
        if mission is not None or not complete:
            return _event_tracking(entry, left, now)
        if entry.get("return_at", 0) > now and entry["end"] <= now:
            return entry
        return None
    entry = entry.copy()
    entry.pop("return_at", None)
    if mission is None and not complete:
        return entry
    end = now + left if left is not None else entry["end"]
    if mission is None:
        end = min(end, now)
    ready = end + (entry["ready"] - entry["end"])
    return {**entry, "end": end, "ready": ready} if mission is not None or now < ready else None


def sync_tracked(tracked: list[dict], missions: list[dict], settings: dict, now: float, complete: bool = True,
                 wanted: list[dict] | None = None, by_return: bool = False) -> list[dict]:
    """Met à jour les Fouilles suivies d'après « Missions en cours ».

    - en mode retour, une place encore occupée à son échéance est revue 5 à 10 s après la nouvelle fin ;
    - sinon, une Fouille encore en cours : sa fin est celle que le jeu affiche (retards compris) et le délai tiré reste le même ;
    - une Fouille terminée (absente de la liste) : sa place reste occupée jusqu'à sa fin + délai, puis elle est oubliée (la place
      est libre) ; si la liste lue ne compte pas autant de Fouilles que le compteur du jeu (`complete` faux), rien n'est oublié ;
    - une Fouille du jeu que le bot ne suivait pas (lancée à la main, bot redémarré…) est adoptée par une Fouille réglée libre
      (`wanted`, voir excavations.slots) de la même planète et de la même durée ; une Fouille suivie sans numéro (ancien suivi)
      reçoit de même celui d'une Fouille réglée libre."""
    wanted = slots(settings, []) if wanted is None else wanted
    out: list[dict] = []
    matched: set[int] = set()
    for entry in tracked:
        index = next((i for i, m in enumerate(missions) if i not in matched and m["origin"] == entry["planet"] and m["site"] == entry["site"]), None)
        if index is not None:
            matched.add(index)
        mission = missions[index] if index is not None else None
        updated = _sync_entry(entry, mission, now, complete, by_return)
        if updated is not None:
            out.append(updated)
    taken = {(t["planet"], t["slot"]) for t in out if t.get("slot") is not None}

    def free_slot(planet: str, duration) -> int | None:
        index = next((w["index"] for w in wanted if w["planet"] == planet and w["duration"] == duration and (planet, w["index"]) not in taken), None)
        if index is not None:
            taken.add((planet, index))
        return index

    out = [t if t.get("slot") is not None else {**t, "slot": free_slot(t["planet"], t["duration"])} for t in out]
    for i, m in enumerate(missions):
        if i in matched:
            continue
        index = free_slot(m["origin"], m["duration"])
        if index is None:
            continue
        end = now + (m["left"] or 0)
        out.append({"planet": m["origin"], "slot": index, "duration": m["duration"], "site": m["site"], "end": end, "ready": end + draw_delay(settings)})
    return out


class IncompleteSiteList(GameUiError):
    """Le jeu annonce des sites mais la carte ne les a pas chargés."""


@dataclass
class PassState:
    """Ce qui s'est passé pendant un passage (gardé même si le passage est interrompu) : lancées, en cours, retenues, raison d'arrêt."""

    launched: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)  # Fouilles libres qui attendent le départ groupé ou l'arrivée de Mira
    waiting: int = 0
    stop: str = ""


class ExcavationPass(ExcavationEventMixin, ExplorationPass):
    """Relevé du jour puis lancement des Fouilles des lignes réglées, dans la limite des places de chaque ligne et du jeu."""

    feature_id = "excavations"
    _over_budget = False  # le dernier lancement a été refusé pour son coût en RT (plafond réglé)

    # ------------------------------------------------------------------ relevé du jour
    def _planets_of(self, settings: dict) -> list[str]:
        return list(dict.fromkeys(w["planet"] for w in slots(settings, self._all_planets())))

    async def _site_candidates(self, planet: str) -> list[dict]:
        """Le relevé quotidien et le départ utilisent les mêmes règles de récupération."""
        try:
            sites = await self._find_sites(planet)
        except IncompleteSiteList:
            known = self.store.candidate_sites(planet, [], incomplete=True)
            if not known:
                raise
            return known
        await self._remember(planet)
        return self.store.candidate_sites(planet, sites, bool(self.map_view.get("incomplete")))

    async def _sites_of(self, planets: list[str]) -> tuple[dict, list[str]]:
        sites: dict = {}
        problems: list[str] = []
        for planet in planets:
            try:
                sites[planet] = await self._site_candidates(planet)
                if any(s.get("source") == "mémoire" for s in sites[planet]):
                    problems.append(f"{planet} · carte incomplète, derniers sites connus conservés")
                    self.bot.log(f"Fouilles · {problems[-1]}.", event=True)
            except GameUiError as exc:
                problems.append(f"{planet} : {exc}")
                self.bot.log(f"Fouilles : pas de site libre relevé pour {planet} ({exc}).", "warn", event=True, kind="failure")
        return sites, problems

    async def _complete_daily(self, settings: dict) -> None:
        """Planètes de départ choisies après le relevé du jour : leurs sites sont relevés maintenant (une fois par jour chacune)."""
        missing = [p for p in self._planets_of(settings) if p not in self.store.daily()["tried"]]
        if not missing:
            return
        sites, problems = await self._sites_of(missing)
        self.store.add_sites(sites, missing, " ; ".join(problems))
        found = ", ".join(f"{p} → {v[0]['address']}" for p, v in sites.items() if v) or "aucun"
        self.bot.log(f"Fouilles : sites relevés pour {', '.join(missing)} — le plus proche : {found}.", event=True)

    async def _daily_scan(self, settings: dict, source: str) -> None:
        planets = self._planets_of(settings)
        sites, problems = await self._sites_of(planets)
        max_active = None
        try:
            await self._open_excavations()
            counters = await self._eval(COUNTERS_JS)
            max_active = counters["excavations"][1] if counters.get("excavations") else None
        except GameUiError as exc:
            problems.append(f"compteur des Fouilles : {exc}")
        self.store.set_daily(sites, max_active, source, " ; ".join(problems), tried=planets)
        found = ", ".join(f"{p} → {len(v)} site(s), le plus proche {v[0]['address']}" for p, v in sites.items() if v) or "aucun"
        self.bot.log(f"Fouilles : relevé du jour ({source}) — {found} ; Fouilles actives au plus : {max_active}.", event=True)

    async def _find_sites(self, planet: str) -> list[dict]:
        coords = self._coords(planet)
        found = await self._search_map(planet, lambda objects, bounds: nearest_sites(objects, coords, bounds))
        view = describe_view(self.map_view)
        if found:
            self.bot.log(f"Fouilles : carte lue autour de {planet} ({view}).")
            return found
        rows = await self._eval(FREE_ROWS_JS)  # secours : la liste « Ensemble », classée par la formule des adresses
        if rows:
            ranked = sorted(rows, key=lambda a: (formula_distance(coords or "", a) is None, formula_distance(coords or "", a) or 0.0))
            return [{"address": a, "distance": formula_distance(coords or "", a), "source": "formule"} for a in ranked[:SITES_KEPT]]
        announced = self.map_view.get("free_announced") or 0
        if announced and not self.map_view.get("free_read"):  # le jeu en annonce, le bot n'en lit aucun : lecture incomplète
            raise IncompleteSiteList(f"le jeu annonce {announced} planète(s) libre(s) mais aucune n'a pu être lue ({view})")
        if self.map_view.get("incomplete"):
            raise IncompleteSiteList(f"lecture de la galaxie incomplète, aucun emplacement repéré ({view})")
        if self.store.daily()["sites"].get(planet):
            self.store.add_sites({planet: []}, [planet])
        raise GameUiError(f"aucun emplacement libre trouvé autour de la planète ({view})")

    # ------------------------------------------------------------------ page Fouille
    async def _open_excavations(self) -> None:
        await self._goto(EXCAVATION_PATH)
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end:
            if await self.page.evaluate(MARK_TARGET_JS, TARGET_ATTRIBUTE) and (await self._eval(COUNTERS_JS)).get("excavations"):
                await self.page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)
                await wait_missions_loaded(self.page)
                return
            await asyncio.sleep(0.25)
        raise GameUiError("la page Opérations › Fouille ne s'affiche pas")

    async def _counters(self) -> dict:
        raw = await self._eval(COUNTERS_JS)
        if not raw.get("excavations") or not raw.get("missions"):
            raise GameUiError("compteurs de Fouilles illisibles")
        return raw

    def next_due(self) -> float | None:
        """Minuteur ordinaire, conservé pendant que les retours de l’évènement ont priorité."""
        # Une heure déjà passée = place libre que ce passage n'a pas pu remplir : on ne repasse pas toutes les minutes.
        now, s, tracked = time.time(), self.store.get(), self.store.tracked()
        upcoming = [t["ready"] for t in tracked if t["ready"] > now]
        if self.store.event_running(now):
            upcoming.extend(self.store.pending_slots.values())
        sync = s["sync"] and not self.store.event_running(now)  # pendant l'évènement, chaque Fouille repart seule
        late = next_wake(slots(s, self._all_planets()), tracked, now, self.store.mira_cut(), sync)  # départ retardé de Mira
        return min([*upcoming, *([late] if late else []), *self.event_wakes()], default=None)

    @staticmethod
    def _full(counters: dict) -> str:
        (exc, exc_max), (mis, mis_max) = counters["excavations"], counters["missions"]
        if exc >= exc_max:
            return f"toutes les Fouilles possibles sont en cours ({exc}/{exc_max})"
        if mis >= mis_max:
            return f"plus de place pour une mission active ({mis}/{mis_max})"
        return ""

    # ------------------------------------------------------------------ passage
    async def run_pass(self) -> str:
        s = self.store.get()
        wanted = slots(s, self._all_planets())
        unset = "Fouilles non réglées (équipe ou délai avant relance, onglet Fouilles), rien à lancer"
        if s["delay_min"] is None or any(not w["units"] for w in wanted) or (not wanted and not s["units"]):
            return unset
        if not wanted:
            return "aucune planète connue : lancez un scan des planètes (Réglages › Compte et univers)"
        state = PassState()
        try:
            if self.store.daily_due():
                await self._daily_scan(s, "quotidien")
            else:
                await self._complete_daily(s)
            self._event = await self._read_event(s)
            await self._open_excavations()
            tracked, busy = await self._read_tracked(s, wanted)
            await self._serve_all(wanted, s, tracked, busy, state)
        except Interrupted as exc:
            state.stop = f"interrompu ({exc})"
        except GameUiError as exc:
            self.bot.log(f"Fouilles : {exc}.", "warn", event=True, kind="failure")
            state.stop = f"arrêté ({exc})"
        finally:
            self.store.returning_slots.clear()
        return self._report(state)

    async def _read_tracked(self, s: dict, wanted: list[dict]) -> tuple[list[dict], set[str]]:
        """Lit « Missions en cours », mesure la réduction de Mira sur ses Fouilles et met à jour les Fouilles suivies.
        Renvoie (Fouilles suivies, sites déjà occupés par une Fouille du jeu ou du suivi)."""
        async def read():
            return await self.page.evaluate(MISSIONS_JS, "Fouille"), (await self._counters())["excavations"]

        (missions, (_, capacity)), complete = await stable_read(read, lambda v: len(v[0]) == v[1][0])
        if complete:
            self._add_sixth(wanted, capacity)
        if not complete:
            self.bot.log(f"Fouilles : {len(missions)} Fouille(s) lue(s) dans « Missions en cours » pour un compteur différent ; aucune place n'est libérée ce passage.", "warn", event=True)
        now = time.time()
        measured, cut = measure_cut(self.store.tracked(), missions, now)
        if cut is not None:
            self.store.set_mira_cut(cut)
            self.bot.log(f"Fouilles : réduction de durée de Mira Venn mesurée sur le jeu : {cut * 100:.1f} %.", event=True)
        by_return = self.store.follows_returns(now)
        if by_return:
            self.store.returning_slots = {(t["planet"], t["slot"]) for t in measured
                                          if t.get("slot") is not None and t.get("return_at", t["end"]) <= now}
        if complete:
            for key, due in list(self.store.pending_slots.items()):
                if due <= now:
                    self.store.returning_slots.add(key)
                    del self.store.pending_slots[key]
        tracked = sync_tracked(measured, missions, s, now, complete, wanted, by_return)
        self.store.set_tracked(tracked)
        return tracked, {m["site"] for m in missions} | {t["site"] for t in tracked}

    async def _serve_all(self, wanted: list[dict], s: dict, tracked: list[dict], busy: set[str], state: PassState) -> None:
        """Parcourt les Fouilles réglées : lance les libres, laisse attendre celles d'un groupe pas encore relançable."""
        stuck: set[str] = set()  # planètes sans site libre ou dont un lancement a échoué : leurs autres Fouilles attendent
        cut = self.store.mira_cut()
        # Une lecture manquée des objectifs ne doit pas réactiver les départs groupés.
        sync = s["sync"] and self._pre is None and not self.store.event_running()
        reserve = site_reserve(wanted, tracked, cut, sync)  # emplacements gardés pour Mira, qui part après les autres
        late = {(w["planet"], w["index"]) for w in late_mira(wanted, cut, sync)}
        for slot in serving_order(wanted, cut, sync):
            if any((t["planet"], t.get("slot")) == (slot["planet"], slot["index"]) for t in tracked):
                state.waiting += 1  # Fouille en cours (ou délai avant relance pas écoulé)
                continue
            if (slot["planet"], slot["index"]) in late:
                reserve[slot["planet"]] -= 1  # son tour est venu : l'emplacement gardé est le sien
            if slot["planet"] in stuck:
                continue
            hold = self._hold_until(slot, s)
            if hold is not None:  # attend le départ de la veille, sans bloquer les autres Fouilles de la planète
                if self.store.follows_returns(time.time()):
                    self.store.defer_slot(slot, hold)
                state.held.append(f"{slot['planet']}, Fouille {slot['index'] + 1} attend le départ autorisé ({datetime.fromtimestamp(hold, planning.TIMEZONE):%d/%m %H:%M})")
                continue
            extra = self._supplement(slot)
            if extra and self._supplement_hours(extra[0], tracked, s) is None:
                state.held.append(f"{slot['planet']}, sixième Fouille en attente d’une durée utile")
                continue
            verdict, at = decide(slot, wanted, tracked, time.time(), cut, sync)
            if verdict != GO:
                state.held.append(self._held_text(slot, verdict, at))
                continue
            state.stop, sentence = await self._serve(slot, s, tracked, busy, wanted, reserve.get(slot["planet"], 0))
            if state.stop:
                return
            if sentence is None:
                if reserve.get(slot["planet"], 0) <= 0:  # sinon Mira, qui passe après, a encore son emplacement à essayer
                    stuck.add(slot["planet"])
            else:
                state.launched.append(sentence)

    def _held_text(self, slot: dict, verdict: str, at: float | None) -> str:
        """Phrase du journal : pourquoi une Fouille libre ne part pas encore (départ groupé, arrivée de Mira alignée)."""
        when = datetime.fromtimestamp(at, planning.TIMEZONE).strftime("%H:%M") if at else "?"
        who = f"{slot['planet']}, Fouille {slot['index'] + 1}"
        if verdict == DEFER:
            text = f"{who} (avec Mira Venn) partira à {when} pour arriver en même temps que les autres"
        else:
            text = f"{who} attend le prochain départ groupé (autres Fouilles relançables vers {when})"
        self.bot.log(f"Fouilles : {text}.", event=True)
        return text

    async def _serve(self, slot: dict, s: dict, tracked: list[dict], busy: set[str], wanted: list[dict], keep: int = 0) -> tuple[str, str | None]:
        """Lance une Fouille réglée libre, en laissant à Mira les `keep` emplacements les plus proches. Renvoie (raison d'arrêt général, phrase du lancement ou None si rien n'est parti)."""
        stop = self._full(await self._counters())
        if stop:
            return stop, None
        room, why = await self._mission_room()  # places gardées libres et priorités (onglet Places de mission)
        if room <= 0:
            return f"plus de place de mission ({why})", None
        planet = slot["planet"]
        site = await self._free_site(slot, busy, keep)
        if site is None:
            await self._open_excavations()  # le relevé a laissé le bot sur la carte : la planète suivante lit les compteurs
            return "", None
        sentence, slot = await self._launch_chosen(slot, s, site, tracked)
        if sentence is None:
            return "", None
        now = time.time()
        end = now + slot["duration"] * 3600
        # `cycle` : début du départ groupé ; `hero` + `launched_at` : de quoi mesurer la réduction de Mira à la lecture suivante.
        ready = end if self.store.follows_returns(now) else end + draw_delay(s)
        tracked.append({"planet": planet, "slot": slot["index"], "duration": slot["duration"], "site": site, "end": end, "ready": ready,
                        "launched_at": now, "cycle": new_cycle(slot, wanted, tracked, now), "hero": ", avec Mira Venn" in sentence,
                        "event": (self._event or self._pre or {}).get("id")})
        self.store.pending_slots.pop((planet, slot["index"]), None)
        self.store.set_tracked(tracked)
        self.after_launch(slot)  # stratégie de l'évènement : cette Fouille prévue est partie
        busy.add(site)
        return "", sentence

    async def _launch_chosen(self, slot: dict, s: dict, site: str, tracked: list[dict]) -> tuple[str | None, dict]:
        """Lance la Fouille avec la durée choisie pour l'évènement, sinon allongée si « Longue fouille pendant sommeil » s'applique.
        Renvoie (phrase ou None, Fouille réellement lancée)."""
        extra = self._supplement(slot)
        if extra:
            hours = self._supplement_hours(extra[0], tracked, s)
            if hours is None:
                return None, slot
            chosen = {**slot, "duration": hours}
            sentence = await self._launch(chosen, site)
            if sentence:
                current = self._supplement(slot)
                if current and current[0]["event_id"] == extra[0]["event_id"]:
                    strategy, lane = current
                    lane["items"].append({"start": round(time.time()), "hours": hours, "launched": True})
                    self.store.set_strategy(strategy)
            return sentence, chosen
        long = self._event_slot(slot, s, tracked)
        if long is None:  # hors évènement : longue fouille pendant sommeil, raccourcie si la veille approche
            base = self._long_slot(slot, s)
            long = self._approach_slot(base or slot, s) or base
        if long is None:
            return await self._launch(slot, site), slot
        self._over_budget = False
        sentence = await self._launch(long, site)
        if sentence is None and self._over_budget:  # trop cher en RT : la durée réglée part à la place, sans bloquer la planète
            self.bot.log(f"Fouilles : {slot['planet']}, la Fouille de {long['duration']} h dépasse le plafond de RT, retour à {slot['duration']} h.", event=True)
            return await self._launch(slot, site), slot
        return sentence, long

    def _long_slot(self, slot: dict, s: dict) -> dict | None:
        """« Longue fouille pendant sommeil » : la Fouille réglée avec la durée qui finit au plus près du réveil du bot, quand c'est
        la dernière avant une pause du planning. None : la Fouille part comme réglée."""
        if not s.get("long_sleep") or self.bot.scheduler.store.ignores_planning(self.feature_id):
            return None
        now = datetime.now(planning.TIMEZONE)
        choice = longer_duration(slot["duration"], DURATIONS, now, s["delay_min"], self.bot.planning.get())
        if choice is None:
            return None
        hours, wake = choice
        self.bot.log(f"Fouilles : longue fouille pendant sommeil — {slot['planet']}, Fouille {slot['index'] + 1} : {slot['duration']} h → {hours} h "
                     f"(réveil du bot {planning.describe(wake, now)}).", event=True)
        return {**slot, "duration": hours}

    async def _free_site(self, slot: dict, busy: set[str], keep: int = 0) -> str | None:
        """Écarte toutes les Fouilles en cours, puis réserve les `keep` premiers sites à Mira."""
        planet = slot["planet"]
        try:
            sites = await self._site_candidates(planet)
        except GameUiError as exc:
            self._skip(planet, f"relevé des emplacements libres impossible : {exc}", failed=True)
            if isinstance(exc, IncompleteSiteList):
                self.store.retry_map(slot)
            return None
        if any(s.get("source") != "mémoire" for s in sites):
            self.store.add_sites({planet: sites}, [planet])
        free = [s for s in sites if s["address"] not in busy]
        if len(free) <= keep:
            kept = f" (dont {keep} gardé(s) pour Mira Venn)" if keep and free else ""
            if any(s.get("source") == "mémoire" for s in sites):
                self.store.retry_map(slot)
                self._skip(planet, "carte incomplète, aucun site connu disponible" + kept)
            else:
                self._skip(planet, "aucun emplacement libre sans Fouille en cours" + kept)
            return None
        site = free[keep]["address"]
        if free[keep].get("source") == "mémoire":
            self.bot.log(f"Fouilles : {planet}, carte incomplète, vérification du site mémorisé {site}.", event=True)
        return site

    @staticmethod
    def _report(state: PassState) -> str:
        parts = [f"{len(state.launched)} Fouille(s) lancée(s)" + (" : " + ", ".join(state.launched) if state.launched else "")]
        if state.waiting:
            parts.append(f"{state.waiting} Fouille(s) déjà en cours")
        if state.held:
            parts.append(f"{len(state.held)} Fouille(s) retenue(s) : " + ", ".join(state.held))
        if state.stop:
            parts.append(state.stop)
        return " ; ".join(parts)

    def _skip(self, planet: str, reason: str, *, failed: bool = False) -> None:
        self.bot.log(f"Fouilles : {planet} sautée ({reason}).", event=True, kind="failure" if failed else "info")

    async def _launch(self, line: dict, site: str) -> str | None:
        """Prépare et lance une Fouille réglée (`line` : planète, équipe, durée, Mira) vers le site. None : rien n'est lancé."""
        page = self.page
        planet = line["planet"]
        await self._open_excavations()
        await self._select_planet(planet)
        await self._settle(planet)
        if not await self._fill_target(site):
            self._skip(planet, f"cible {site} refusée par le jeu", failed=True)
            return None
        for name, qty in line["units"].items():
            field = page.get_by_label(f"Quantité {name}", exact=True)
            if not await field.count():
                self._skip(planet, f"unité « {name} » absente", failed=True)
                return None
            await self._guard()
            await human.click(page, field.first, self.settings)
            await field.first.fill(str(qty))
        if not await self._choose_duration(line["duration"]):
            self._skip(planet, f"durée de {line['duration']} h indisponible", failed=True)
            return None
        hero = await self._pick_mira() if line["mira"] else ""
        if not await self._within_rt_budget(planet):
            return None
        go = page.get_by_role("button", name=LAUNCH_NAME)
        if not await wait_enabled(go):  # le jeu valide l'équipe et les coûts un instant après la saisie
            self._skip(planet, f"« Lancer la fouille » indisponible — {await launch_reason(page, LAUNCH_STATE_JS)}")
            return None
        await self._guard()
        await human.think(self.settings)
        # Une Fouille manuelle peut avoir commencé depuis la lecture de la carte.
        before = await self._counters()
        missions = await page.evaluate(MISSIONS_JS, "Fouille")
        if len(missions) != before["excavations"][0] or any(not m["site"] for m in missions):
            self._skip(planet, "impossible de vérifier toutes les adresses des fouilles en cours", failed=True)
            return None
        if any(m["site"] == site for m in missions):
            self._skip(planet, f"fouille déjà en cours sur {site}")
            return None
        if self.store.night_wait(line):  # la préparation peut avoir commencé juste avant minuit
            self._skip(planet, "repos nocturne des Fouilles de l’évènement")
            return None
        await human.click(page, go.first, self.settings)
        sentence = f"{describe(line)} vers {site}{hero}"
        await self._confirm_launch(before, sentence)
        return sentence

    async def _within_rt_budget(self, planet: str) -> bool:
        """Garde-fou : le coût en RT affiché pour cette Fouille ne dépasse pas le maximum réglé. Sans plafond : toujours vrai.
        Un coût illisible avec un plafond réglé n'est jamais deviné : rien n'est lancé."""
        limit = self.store.get().get("max_rt")
        if not limit:
            return True
        end = time.monotonic() + READY_SECONDS
        cost = None
        while cost is None and time.monotonic() < end:  # le jeu affiche « — » un instant après la saisie
            cost = parse_rt(await self.page.evaluate(RT_REQUIRED_JS))
            if cost is None:
                await asyncio.sleep(0.25)
        if cost is None:
            self._skip(planet, "coût en RT illisible alors qu'un plafond est réglé", failed=True)
            return False
        if cost > limit:
            self._skip(planet, f"coût de {cost:g} RT au-dessus du maximum réglé ({limit:g} RT)")
            self._over_budget = True
            return False
        return True

    async def _choose_duration(self, hours: int) -> bool:
        button = self.page.locator("main").get_by_role("button", name=f"{hours} heures", exact=True)
        if not await button.count():
            return False
        if await button.first.get_attribute("aria-pressed") != "true":
            await self._guard()
            await human.click(self.page, button.first, self.settings)
            await asyncio.sleep(0.3)
        return await button.first.get_attribute("aria-pressed") == "true"

    async def _pick_mira(self) -> str:
        """Affecte Mira Venn si elle est disponible ; sinon la Fouille part sans héros (choix du joueur)."""
        page = self.page
        state = await page.evaluate(MARK_MIRA_JS, HERO_ATTRIBUTE)
        if state == "checked":
            return ", avec Mira Venn"
        if state != "marked":
            self.bot.log("Fouilles : Mira Venn n'est pas disponible, la Fouille part sans héros.", event=True)
            return ", sans héros (Mira Venn occupée)"
        try:
            await self._guard()
            await human.click(page, page.locator(f"[{HERO_ATTRIBUTE}]").first, self.settings)
        finally:
            await page.evaluate(CLEAR_MARK_JS, HERO_ATTRIBUTE)
        await asyncio.sleep(0.3)
        if await page.evaluate(MIRA_CHECKED_JS):
            return ", avec Mira Venn"
        self.bot.log("Fouilles : Mira Venn n'a pas pu être sélectionnée, la Fouille part sans héros.", "warn", event=True)
        return ", sans héros"

    async def _confirm_launch(self, before: dict, sentence: str) -> None:
        """Le compteur « Fouilles actives » doit monter après le clic ; sinon le lancement est « non confirmé »."""
        end = time.monotonic() + builder.CONFIRM_SECONDS
        while time.monotonic() < end:
            try:
                now = await self._counters()
            except GameUiError:
                now = None
            if now is not None and now["excavations"][0] > before["excavations"][0]:
                self._unconfirmed = 0
                self.bot.log(f"Fouille lancée : {sentence}.", event=True, kind="launch")
                return
            await asyncio.sleep(0.3)
        self._unconfirmed += 1
        self.bot.log(f"Clic sur « Lancer la fouille » fait ({sentence}) mais le compteur n'a pas bougé.", "warn", event=True, kind="attention")
        if self._unconfirmed >= UNCONFIRMED_LIMIT:
            self.bot.scheduler.update(self.feature_id, {"enabled": False})
            self.bot.log("Fouilles désactivées : deux lancements de suite non confirmés. Vérifiez à l'écran avant de les réactiver.", "error", event=True, kind="attention")
            raise Interrupted("désactivée après deux lancements non confirmés")

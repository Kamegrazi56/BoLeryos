"""Exploration : relevé du jour (brèche la plus proche de chaque planète, modèles du jeu) et lancement des explorations.

Relevé sur le vrai jeu (2026-11-07) :
  - Galaxie : la carte est dessinée (canvas) ; à chaque zoom ou recentrage, la page reçoit du serveur la fenêtre visible
    (`/map/continuous/window`) : en mode DETAIL, chaque objet a son type (`BREACH` pour une brèche), son adresse et sa position
    réelle (`positionMilli`). Le bot ne fait que LIRE ces réponses, comme le ferait un joueur qui regarde la carte ; il n'envoie
    aucune requête de plus. En secours seulement, la brèche est choisie par une formule tirée des adresses (même zone A–Z).
  - Opérations › Piliers|Flotte › Exploration : champ « Cible » (la saisie « M795037 » s'affiche « M79 50 37 » et l'adresse validée
    apparaît dessous), champs « Quantité <unité> », listes « Copies » et « Durée nominale », bouton « Lancer l'exploration »
    (« Lancer N explorations » pour N copies ; sinon « Aucune unité sélectionnée. », désactivé) ; fenêtre « Modèles de Piliers|Flotte » avec « Appliquer le modèle ».
  - Compteurs « Explorations quotidiennes » et « Explorations actives » communs au compte (+1 environ 3 s après le lancement).
Le bot ne touche JAMAIS à « Supprimer » (modèle), « Préparer le retour de la flotte », « Mobilisation générale »,
« Activer le champ de force » ni « Désactiver les piliers ».
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from . import builder, excavation_pages, human, interruptions
from .builder import UNCONFIRMED_LIMIT, ConstructionPass
from .exploration_returns import ReturnsTimer
from .exploration_quota import QuotaGuard
from .exploration_auto import auto_fill
from .exploration_units import UnitMemory
from .exploration_map import formula_distance, nearest_from_objects, parse_address  # noqa: F401 — réexportés (tests)
from .explorations import METHODS, plans
from .slots import MISSIONS_COUNT_JS, allowance
from .numbers import norm
from .planets import GameUiError, Interrupted

WINDOW_PATH = "/map/continuous/window"
LIST_PAGE_PATH = "/map/continuous/list/page"  # portions suivantes de la liste « Vue d'ensemble » (25 objets par réponse)
RESPONSE_WAIT_SECONDS = 4.0
LIST_PAGE_WAIT_SECONDS = 3.0
MAX_LIST_PAGES = 12  # portions chargées au plus pour une fenêtre (garde-fou contre une liste sans fin)
ZOOM_STEPS = 6  # dézooms au plus pour trouver une brèche autour d'une planète
PAGE_WAIT_SECONDS = 10.0
MODELS_OPEN_ATTEMPTS = 3  # clics sur « Modèles » si une annonce du jeu avale le clic
TARGET_ATTRIBUTE = "data-bot-target"
TARGET_ATTEMPTS = 2  # saisie de la cible, puis une nouvelle saisie si le jeu ne l'a pas affichée validée
TARGET_RETRY_PAUSE_SECONDS = 1.5
# Le bouton s'appelle « Lancer l'exploration » pour 1 copie et « Lancer 5 explorations » pour 5 (vu sur le vrai jeu le 2026-11-15).
LAUNCH_NAME = re.compile(r"^Lancer (l.exploration|\d+ explorations?)", re.I)

_PRELUDE_JS = """
const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
const ADDRESS = /^[A-Z]\\d{2} \\d{2} \\d{2}$/;
const visible = (el) => el.getClientRects().length > 0;
function targetInput() {
  // La page Opérations garde les formulaires des autres missions, cachés (vu sur le vrai jeu) : seul le champ visible compte.
  for (const label of document.querySelectorAll('main *')) {
    if (label.children.length !== 0 || text(label) !== 'Cible' || !visible(label)) continue;
    let box = label;
    while (box && !box.querySelector('input[type=text], input:not([type])')) box = box.parentElement;
    const input = box && [...box.querySelectorAll('input[type=text], input:not([type])')].find(visible);
    if (input) return input;
  }
  return null;
}
function modelsDialog() {
  return [...document.querySelectorAll('[role=dialog]')].find((d) => /^Modèles de/i.test(d.getAttribute('aria-label') || '')) || null;
}
function modelRows(dialog) {
  return [...dialog.querySelectorAll('button[title="Appliquer le modèle"]')].map((button) => {
    let row = button;
    // Une ligne n'a que deux boutons (Appliquer, Supprimer) : on s'arrête avant l'en-tête de la fenêtre (vu sur le vrai jeu
    // avec un seul modèle Flotte, qui était lu « Nouveau modèle (unités actuelles) »).
    while (row.parentElement && row.parentElement !== dialog && row.parentElement.querySelectorAll('button').length <= 2) row = row.parentElement;
    // Le nom est le texte juste avant « N Unités » (avec un seul modèle, le titre « Modèles enregistrés » est dans le même bloc).
    const leaves = [...row.querySelectorAll('*')].filter((e) => e.children.length === 0 && text(e) !== '').map(text);
    const at = leaves.findIndex((t) => /^\\d[\\d\\s\\u00a0\\u202f]*\\s*Unités?$/i.test(t));
    return { row, button, name: at > 0 ? leaves[at - 1] : '', units: at >= 0 ? Number(leaves[at].replace(/\\D/g, '')) : null };
  });
}
"""

COUNTERS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const out = {};
  for (const [key, label] of [['daily', 'explorations quotidiennes'], ['active', 'explorations actives']]) {
    const leaf = [...document.querySelectorAll('main *')].find((e) => e.children.length === 0 && text(e).toLowerCase().startsWith(label));
    let box = leaf;
    while (box && !/\\d+\\s*\\/\\s*\\d+/.test(text(box))) box = box.parentElement;
    const tail = box ? text(box).slice(Math.max(0, text(box).toLowerCase().indexOf(label))) : '';
    const m = /(\\d+)\\s*\\/\\s*(\\d+)/.exec(tail);
    out[key] = m ? [Number(m[1]), Number(m[2])] : null;
  }
  return out;
}"""
)

MARK_TARGET_JS = (
    "(attribute) => {"
    + _PRELUDE_JS
    + """
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  const input = targetInput();
  if (!input) return false;
  input.setAttribute(attribute, '1');
  return true;
}"""
)

# Adresses affichées sous le champ Cible une fois la saisie validée par le jeu (le champ lui-même n'est pas compté).
TARGET_SHOWN_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const input = targetInput();
  let box = input;
  while (box && box.parentElement && !/^Cible/.test(text(box))) box = box.parentElement;
  if (!box) return [];
  return [...box.querySelectorAll('*')].filter((e) => e.children.length === 0 && e.tagName !== 'INPUT' && ADDRESS.test(text(e))).map(text);
}"""
)

# Contenu du champ Cible visible (diagnostic quand la cible n'est pas validée).
TARGET_VALUE_JS = "() => {" + _PRELUDE_JS + "\n  const input = targetInput();\n  return input ? input.value : null;\n}"

MODELS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const dialog = modelsDialog();
  return dialog ? modelRows(dialog).map((r) => ({ name: r.name, units: r.units })) : null;
}"""
)

MARK_MODEL_JS = (
    "(args) => {"
    + _PRELUDE_JS
    + """
  const [wanted, attribute] = args;
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\\s+/g, ' ').trim();
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  const dialog = modelsDialog();
  if (!dialog) return false;
  const row = modelRows(dialog).find((r) => norm(r.name) === wanted);
  if (!row) return false;
  row.button.setAttribute(attribute, '1');
  return true;
}"""
)

# Ce que la page dit du lancement : libellés des gros boutons d'action (« AUCUNE UNITÉ SÉLECTIONNÉE. », « LANCER… »…) et
# lignes « Énergie requise », « RT requis », « Réserves de Trame » avec leur valeur (relevé du 03/11 : valeur après le libellé).
LAUNCH_STATE_JS = """() => {
  const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
  const shown = (el) => el.getClientRects().length > 0;
  const buttons = [...document.querySelectorAll('main button')].filter(shown).map(text)
    .filter((t) => /lanc|unit|insuffis|requis|bloqu|manque|trame|énergie/i.test(t) && t.length < 80);
  const leaves = [...document.querySelectorAll('main *')].filter((e) => e.children.length === 0 && shown(e) && text(e));
  const facts = [];
  leaves.forEach((e, i) => {
    if (/^(Énergie requise|RT requis|Réserves de Trame|Équipage requis|Coût estimé)$/i.test(text(e)) && leaves[i + 1]) facts.push(text(e) + ' ' + text(leaves[i + 1]));
  });
  const refus = leaves.map(text).filter(t => t.length < 100 && /^(aucune unité sélectionnée|ressources insuffisantes|énergie insuffisante|cible invalide|équipage insuffisant|soute insuffisante|réserves de trame insuffisantes)[.!]?$/i.test(t));
  return { buttons: [...new Set(buttons)].slice(0, 4), facts: [...new Set([...refus, ...facts])].slice(0, 5) };
}"""

UNITS_SUM_JS = "() => [...document.querySelectorAll('main input[aria-label^=\"Quantité \"]')].reduce((s, i) => s + (Number(i.value) || 0), 0)"

# Secours : lignes « Brèches <adresse> » de l'onglet Ensemble de la Galaxie.
BREACH_ROWS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const out = [];
  for (const b of document.querySelectorAll('button')) {
    const m = /^Brèches?\\s*([A-Z]\\d{2} \\d{2} \\d{2})$/.exec(text(b));
    if (m && !out.includes(m[1])) out.push(m[1]);
  }
  return out;
}"""
)

CLEAR_MARK_JS = "(attribute) => document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute))"


# Défilement vers le bas de la liste « Vue d'ensemble » : le jeu charge alors la portion suivante (vu sur le vrai jeu le 2026-11-22 :
# « Chargement de la portion… »). Renvoie le centre de la liste (pour la molette) ou None si elle est introuvable.
SCROLL_LIST_JS = """() => {
  const row = document.querySelector('.continuous-inspector__list-row');
  let box = row ? row.parentElement : document.querySelector('.continuous-inspector__list');
  while (box && box !== document.body) {
    const overflow = getComputedStyle(box).overflowY;
    if (/(auto|scroll)/.test(overflow) && box.scrollHeight > box.clientHeight + 2) { box.scrollTop = box.scrollHeight; break; }
    box = box.parentElement;
  }
  if (!box || box === document.body) return null;
  const r = box.getBoundingClientRect();
  return [r.left + r.width / 2, r.top + r.height / 2];
}"""


def describe_view(view: dict) -> str:
    """Phrase de diagnostic sur la dernière fenêtre de carte lue (objets lus, total annoncé, planètes libres annoncées)."""
    if not view:
        return "aucune fenêtre de carte reçue"
    total = view.get("total")
    sentence = f"{view['views']} vue(s) de la carte, dernière : {view['objects']} objet(s) lu(s)"
    if total is not None:
        sentence += f" sur {total} annoncé(s)"
    sentence += f" en {view['pages']} page(s)"
    if view.get("free_announced") is not None:
        sentence += f", {view['free_announced']} planète(s) libre(s) annoncée(s) par le jeu dont {view['free_read']} lue(s)"
    if view.get("truncated"):
        sentence += " ; liste non lue jusqu'au bout"
    return sentence


def compact(address: str) -> str:
    """« M79 50 37 » → « M795037 » (saisie du champ Cible)."""
    return address.replace(" ", "")


# ------------------------------------------------------------------------------ passage
class ExplorationPass(QuotaGuard, ReturnsTimer, ConstructionPass):
    """Relevé du jour puis lancement des explorations, planète par planète, dans les limites du compte."""

    feature_id = "explorations"
    track_list_pages = False

    def __init__(self, bot, store) -> None:
        super().__init__(bot)
        self.store = store
        self.units_memory = UnitMemory(self.settings.data_dir)  # poids et fret des unités, dernier envoi (GRAZI-224)
        self.scanning = False
        self._target_debug = ""  # ce que montrait le champ Cible au dernier refus
        self.last_counters: dict | None = None  # derniers compteurs d'exploration lus (quota du jour, places actives)
        self.map_view: dict = {}  # dernière fenêtre de carte lue par `_search_map` (pour le journal et les messages d'échec)

    # ------------------------------------------------------------------ planètes
    def _all_planets(self) -> list[str]:
        names = [p["name"] for p in self.bot.supervisor.scanned_planets]
        return names or self.bot.supervisor.prefs.get()["catalog"]["planets"]

    def _targets(self, settings: dict) -> list[str]:
        if settings["planets"]:  # Exploration : [{"name", …}] ; les autres passes dérivées : une liste de noms
            return [p["name"] if isinstance(p, dict) else p for p in settings["planets"]]
        return self._all_planets()

    def _coords(self, planet: str) -> str | None:
        return next((p.get("coords") for p in self.bot.supervisor.scanned_planets if p["name"] == planet), None)

    # ------------------------------------------------------------------ relevé du jour
    async def scan(self, source: str) -> dict:
        """Relevé à la demande (brèches + modèles). Ne lève jamais : l'échec est dans `error`."""
        if self.scanning:
            return self.store.daily()
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            self.store.set_daily_error(reason[0].upper() + reason[1:])
            return self.store.daily()
        self.scanning = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                await self.bot.claim_bonus()
                await self._daily_scan(self.store.get(), source)
        except (Interrupted, GameUiError) as exc:
            self.store.set_daily_error(f"Relevé impossible : {exc}")
            self.bot.log(f"Exploration : relevé impossible ({exc}).", "warn", event=True)
        finally:
            self.scanning = False
        return self.store.daily()

    async def scan_models(self, source: str) -> dict:
        """Relève seulement les modèles Piliers et Flotte (au démarrage : ils servent à régler l'exploration), sans chercher
        les brèches. Ne lève jamais : renvoie {"error": raison} en cas d'échec."""
        if self.scanning:
            return {"error": "relevé déjà en cours"}
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            return {"error": reason[0].upper() + reason[1:]}
        self.scanning = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                await self.bot.claim_bonus()
                models, problems = await self._read_all_models()
            self.store.set_models(models, source, " ; ".join(problems))
            counts = ", ".join(f"{METHODS[m]} {len(v)}" for m, v in models.items())
            if problems:  # les anciens modèles sont gardés : on n'annonce pas un relevé réussi
                self.bot.log(f"Exploration : relevé des modèles incomplet ({source}) — {' ; '.join(problems)}. "
                             f"Anciens modèles gardés : {counts}.", "warn", event=True)
            else:
                self.bot.log(f"Exploration : modèles relevés ({source}) — {counts}.", event=True)
            return {"error": " ; ".join(problems)}
        except (Interrupted, GameUiError) as exc:
            self.bot.log(f"Exploration : relevé des modèles impossible ({exc}).", "warn", event=True)
            return {"error": f"Relevé impossible : {exc}"}
        finally:
            self.scanning = False

    async def _read_all_models(self) -> tuple[dict, list[str]]:
        """Modèles de chaque moyen ; en cas d'échec, les anciens sont gardés et la raison est rendue."""
        models: dict = {}
        problems: list[str] = []
        previous = self.store.daily()["models"]
        for method, label in METHODS.items():
            try:
                models[method] = await self._read_models(method)
            except GameUiError as exc:
                problems.append(f"modèles {label} : {exc}")
                models[method] = previous.get(method, [])
        return models, problems

    async def _find_breaches(self, planets: list[str]) -> tuple[dict, list[str]]:
        breaches: dict = {}
        problems: list[str] = []
        for planet in planets:
            try:
                breaches[planet] = await self._find_breach(planet)
                await self._remember(planet)
            except GameUiError as exc:
                problems.append(f"{planet} : {exc}")
                self.bot.log(f"Exploration : pas de brèche relevée pour {planet} ({exc}).", "warn", event=True, kind="failure")
        return breaches, problems

    async def _complete_daily(self, settings: dict) -> None:
        """Planètes choisies après le relevé du jour : leur brèche est cherchée maintenant (une fois par jour chacune)."""
        missing = [p for p in self._targets(settings) if p not in self.store.daily()["tried"]]
        if not missing:
            return
        breaches, problems = await self._find_breaches(missing)
        self.store.add_breaches(breaches, missing, " ; ".join(problems))
        found = ", ".join(f"{p} → {b['address']}" for p, b in breaches.items()) or "aucune"
        self.bot.log(f"Exploration : brèches relevées pour {', '.join(missing)} — {found}.", event=True)

    async def _daily_scan(self, settings: dict, source: str) -> None:
        planets = self._targets(settings)
        breaches, problems = await self._find_breaches(planets)
        models, model_problems = await self._read_all_models()
        problems += model_problems
        self.store.set_daily(breaches, models, source, " ; ".join(problems), tried=planets)
        found = ", ".join(f"{p} → {b['address']}" for p, b in breaches.items()) or "aucune"
        self.bot.log(f"Exploration : relevé du jour ({source}) — brèches : {found} ; modèles : "
                     + ", ".join(f"{METHODS[m]} {len(v)}" for m, v in models.items()) + ".", event=True)

    async def _find_breach(self, planet: str) -> dict:
        """Brèche la plus proche de la planète : carte recentrée sur elle, puis dézooms jusqu'à voir au moins une brèche."""
        coords = self._coords(planet)
        found = await self._search_map(planet, lambda objects, bounds: nearest_from_objects(objects, coords, bounds))
        if found is not None:
            return found
        fallback = await self._formula_breach(coords)
        if fallback is not None:
            return fallback
        raise GameUiError(f"aucune brèche trouvée autour de la planète ({describe_view(self.map_view)})")

    async def _search_map(self, planet: str, pick):
        """Galaxie recentrée sur la planète, puis dézooms : renvoie le premier résultat non vide de `pick(objets, bornes)`
        sur une fenêtre détaillée de la carte (positions réelles reçues du serveur), ou None.

        Le serveur ne livre que 25 objets par réponse, les emplacements libres en dernier : si `pick` ne trouve rien, la liste
        est descendue (comme le ferait un joueur) pour charger les portions suivantes, puis `pick` regarde l'ensemble."""
        async with self._map_responses(planet) as (pending, portions):
            return await self._read_map(pick, pending, portions)

    @asynccontextmanager
    async def _map_responses(self, planet: str) -> AsyncIterator[tuple[list, list]]:
        """Écoute les fenêtres et les pages de liste pendant une recherche sur la carte."""
        page = self.page
        self.map_view = {}
        if page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] != "galaxy":
            await self._goto("galaxy")
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end and not await page.get_by_role("button", name="Dézoomer", exact=True).count():
            await asyncio.sleep(0.25)
        await self._select_planet(planet)
        await self._settle(planet)
        pending: list[asyncio.Future] = []
        portions: list[asyncio.Future] = []

        def on_response(response) -> None:
            if LIST_PAGE_PATH in response.url:
                payload = excavation_pages.read_page(response) if self.track_list_pages else response.json()
                portions.append(asyncio.ensure_future(payload))
            elif WINDOW_PATH in response.url:
                pending.append(asyncio.ensure_future(response.json()))

        page.on("response", on_response)
        try:
            yield pending, portions
        finally:
            page.remove_listener("response", on_response)

    async def _read_map(self, pick: Callable, pending: list, portions: list, issues: list[str] | None = None) -> dict | None:
        action, seen_detail, views = "Recentrer la carte", False, 0
        for _ in range(ZOOM_STEPS + 2):
            before = len(pending)
            await self._click_named(action)
            projection = await self._next_window(pending, before)
            if projection is None:  # pas de nouvelle fenêtre (déjà centrée) : on élargit
                if issues is not None and action != "Recentrer la carte":
                    issues.append(action)
                action = "Dézoomer"
                continue
            objects = projection.get("objects") or []
            if projection.get("mode") == "DETAIL" or objects:
                seen_detail = True
                views += 1
                self.map_view = self._view_of(projection, objects, views)
                found = pick(objects, projection.get("boundsMilli"))
                if not found and (projection.get("pagination") or {}).get("nextAfterRef"):
                    objects = objects + await self._more_objects(projection, portions)
                    if issues is not None and self.map_view["truncated"]:
                        issues.append("liste")
                    found = pick(objects, projection.get("boundsMilli"))
                if found:
                    return found
                action = "Dézoomer"
                continue
            if not seen_detail and action != "Zoomer":  # vue d'ensemble trop éloignée : on se rapproche une fois
                action = "Zoomer"
                continue
            break
        return None

    def _view_of(self, projection: dict, objects: list, views: int) -> dict:
        """Résumé de la fenêtre reçue pour le journal : objets lus, total annoncé, planètes libres annoncées par le jeu."""
        summary = projection.get("summary") or {}
        return {"views": views, "objects": len(objects), "pages": 1, "truncated": False,
                "total": (projection.get("pagination") or {}).get("total"),
                "free_announced": summary.get("freePlanets"), "free_read": self._free_slots(objects)}

    @staticmethod
    def _free_slots(objects: list) -> int:
        return sum(1 for o in objects if isinstance(o, dict) and o.get("kind") == "FREE_SLOT")

    async def _more_objects(self, projection: dict, portions: list) -> list:
        """Lit au plus MAX_LIST_PAGES portions supplémentaires pour la fenêtre courante."""
        extra, seen = [], set()
        after = (projection.get("pagination") or {}).get("nextAfterRef")
        for _ in range(MAX_LIST_PAGES):
            if not after:
                break
            if self.track_list_pages:
                data = await excavation_pages.next_page(portions, projection, after, seen, self._scroll_list, LIST_PAGE_WAIT_SECONDS)
            else:
                before = len(portions)
                await self._scroll_list()
                data = await self._next_payload(portions, before, "objects", LIST_PAGE_WAIT_SECONDS)
            if data is None:
                self.map_view["truncated"] = True
                break
            extra += [o for o in data.get("objects") or [] if isinstance(o, dict)]
            after = data.get("nextAfterRef")
            self.map_view["pages"] += 1
        else:
            self.map_view["truncated"] = bool(after)
        self.map_view["objects"] += len(extra)
        self.map_view["free_read"] += self._free_slots(extra)
        return extra

    async def _scroll_list(self) -> None:
        """Descend la liste « Vue d'ensemble » jusqu'en bas (la molette est donnée sur la liste, comme le ferait un joueur)."""
        centre = await self._eval(SCROLL_LIST_JS)
        if centre:
            await self.page.mouse.move(centre[0], centre[1])
            await self.page.mouse.wheel(0, -300)  # un petit retour en arrière : la liste déjà en bas ne renverrait aucun défilement
            await asyncio.sleep(0.2)
            await self.page.mouse.wheel(0, 3000)

    async def _next_window(self, pending: list, before: int) -> dict | None:
        data = await self._next_payload(pending, before, "projection", RESPONSE_WAIT_SECONDS)
        return data["projection"] if data else None

    async def _next_payload(self, pending: list, before: int, key: str, seconds: float) -> dict | None:
        """Dernière réponse lisible reçue depuis `before` et contenant `key` (liste : `objects`, fenêtre : `projection`)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if len(pending) > before and all(f.done() for f in pending[before:]):
                for future in reversed(pending[before:]):
                    try:
                        data = future.result()
                    except Exception:  # noqa: BLE001 — réponse illisible : on regarde la précédente
                        continue
                    if isinstance(data, dict) and isinstance(data.get(key), (dict, list)):
                        return data
                return None
            await asyncio.sleep(0.1)
        return None

    async def _formula_breach(self, coords: str | None) -> dict | None:
        """Secours : brèches listées dans l'onglet Ensemble, classées par la formule des adresses (même zone d'abord)."""
        rows = await self._eval(BREACH_ROWS_JS)
        if not rows:
            return None
        ranked = sorted(rows, key=lambda a: (formula_distance(coords or "", a) is None, formula_distance(coords or "", a) or 0.0))
        best = ranked[0]
        distance = formula_distance(coords or "", best)
        return {"address": best, "x": None, "y": None, "distance": None if distance is None else round(distance, 1), "source": "formule"}

    async def _read_models(self, method: str) -> list[dict]:
        await self._open_operations(method)
        rows = await self._open_models_dialog()
        await self._close_models_dialog()
        return [r for r in rows if r["name"]]

    # ------------------------------------------------------------------ page Opérations
    async def _open_operations(self, method: str) -> None:
        await self._goto(f"operations?method={method}&mission=EXPLORATION")
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end:
            if await self.page.evaluate(MARK_TARGET_JS, TARGET_ATTRIBUTE) and (await self._eval(COUNTERS_JS)).get("daily"):
                await self.page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)
                return
            await asyncio.sleep(0.25)
        raise GameUiError("la page Opérations › Exploration ne s'affiche pas")

    async def _counters(self) -> dict:
        raw = await self._eval(COUNTERS_JS)
        if not raw.get("daily") or not raw.get("active"):
            raise GameUiError("compteurs d'exploration illisibles")
        self.last_counters = raw  # quota du jour et places d'exploration : servent au calcul des places de mission
        return raw

    async def _mission_room(self) -> tuple[int, str]:
        """Places de mission que cette fonctionnalité peut prendre maintenant (onglet Places de mission) : compteur
        « Missions actives » du jeu, moins les places gardées libres et ce qui manque aux priorités au-dessus.
        Compteur illisible : pas de limite (le jeu refusera de lui-même)."""
        count = await self.page.evaluate(MISSIONS_COUNT_JS)
        if not count:
            return 999, ""
        self.bot.slots.set_seen(count[0], count[1])
        return allowance(self.bot, self.feature_id, count[0], count[1])

    async def _open_models_dialog(self) -> list[dict]:
        """Ouvre la fenêtre des modèles. Une annonce du jeu peut surgir après le clic et l'avaler (vu sur la production,
        « Vos packs sont arrivés à leur terme ») : tant qu'on attend, on la ferme, puis on recommence le clic."""
        for _ in range(MODELS_OPEN_ATTEMPTS):
            await self._click_named("Modèles")
            end = time.monotonic() + PAGE_WAIT_SECONDS / 2
            while time.monotonic() < end:
                rows = await self.page.evaluate(MODELS_JS)
                if rows is not None:
                    return rows
                if await interruptions.dismiss(self.page):
                    break  # annonce fermée : le clic a sans doute été perdu, on clique à nouveau
                await asyncio.sleep(0.2)
        raise GameUiError("la fenêtre des modèles ne s'ouvre pas")

    async def _close_models_dialog(self) -> None:
        dialog = self.page.locator('[role=dialog][aria-label^="Modèles de"]')
        if await dialog.count():
            close = dialog.first.get_by_role("button", name="Fermer", exact=True)
            if await close.count():
                await human.click(self.page, close.first, self.settings)

    # ------------------------------------------------------------------ lancement
    async def run_pass(self) -> str:
        """Un lancement par planète, avec l'envoi de la planète (commun ou le sien) et ses expéditions simultanées."""
        if self.quota_blocked():  # quota du jour atteint puis revérifié : on n'ouvre même pas le jeu
            return "quota quotidien atteint : plus aucune exploration aujourd'hui, reprise demain"
        s = self.store.get()
        self._certain = False  # les retours ne sont sûrs qu'après une lecture réussie en fin de passage
        stale = self.last_counters  # relu pendant le passage : sert à savoir si le quota est atteint à la fin
        common_used = not (s["per_planet"] and s["planets"] and all(p["send"] for p in s["planets"]))
        if common_used and not self._composed(s):
            return "composition non réglée (onglet Exploration), rien à lancer"
        todo = [p for p in plans(s, self._all_planets()) if self._composed(p)]
        if not todo:
            return "aucune planète connue : lancez un scan des planètes (Réglages › Compte et univers)"
        launched: list[str] = []
        skipped = 0
        stop = ""
        try:
            if self.store.daily_due():
                await self._daily_scan(s, "quotidien")
            else:
                await self._complete_daily(s)
            breaches = self.store.daily()["breaches"]
            for plan in todo:
                planet = plan["planet"]
                breach = breaches.get(planet)
                if not breach:
                    skipped += 1
                    self.bot.log(f"Exploration : aucune brèche connue pour {planet}, planète sautée.", "warn", event=True)
                    continue
                await self._open_operations(plan["method"])
                stop, copies, reduced = await self._copies_allowed(plan["copies"])
                if stop:
                    break
                if reduced:  # le compteur ne permet pas tout : on lance ce qui est possible plutôt que de sauter la planète
                    self.bot.log(f"Exploration : {planet} : {copies} expédition(s) sur {plan['copies']} demandées ({reduced}).", event=True)
                    plan = {**plan, "copies": copies}
                outcome = await self._launch(planet, breach, plan)
                if outcome is None:
                    skipped += 1
                else:
                    launched.append(outcome)
                await self._remember(planet)
        except Interrupted as exc:
            return self._summary(launched, skipped, f"interrompu ({exc})")
        except GameUiError as exc:
            self.bot.log(f"Exploration : {exc}.", "warn", event=True, kind="failure")
            return self._summary(launched, skipped, f"arrêté ({exc})")
        tracked = await self._track_returns(todo[0]["method"])
        # Planète sautée, quota du jour ou places de mission du compte épuisés : ce n'est pas un retour d'exploration qui les libère.
        self._certain = tracked and not skipped and not stop.startswith(("quota", "plus de place de mission"))
        if note := self.note_quota(stop.startswith("quota") or self._quota_full(stale)):
            self.bot.log(note, event=True)
        return self._summary(launched, skipped, stop)

    def _quota_full(self, stale: dict | None) -> bool:
        """Vrai si un compteur lu pendant ce passage (pas `stale`, celui d'avant) montre le quota atteint, y compris après un lancement."""
        if self.last_counters is stale:
            return False
        daily = (self.last_counters or {}).get("daily")
        return bool(daily) and daily[0] >= daily[1]

    def next_due(self) -> float | None:
        """Quota atteint et revérifié : prochain passage demain ; sinon, le plus proche retour d'exploration."""
        return self.tomorrow() if self.quota_blocked() else super().next_due()

    def needs_loop(self) -> bool:
        return False if self.quota_blocked() else super().needs_loop()

    @staticmethod
    def _composed(plan: dict) -> bool:
        key = {"model": "model", "auto": "auto_units"}.get(plan["composition"], "units")
        return bool(plan[key])

    async def _copies_allowed(self, wanted: int) -> tuple[str, int, str]:
        """(arrêt du passage, copies à lancer, raison de la réduction). Le bot lance tout ce que les compteurs permettent
        (quota quotidien, explorations actives, places de mission) ; il ne s'arrête que s'il n'y a plus aucune place."""
        stop, copies, reduced = self._room(await self._counters(), wanted)
        if stop:
            return stop, 0, ""
        room, why = await self._mission_room()  # une copie = une place de mission jusqu'au retour
        if room <= 0:
            return f"plus de place de mission ({why})", 0, ""
        if room < copies:
            copies, reduced = room, f"{room} place(s) de mission disponible(s) ({why})"
        return "", copies, reduced

    @staticmethod
    def _room(counters: dict, copies: int) -> tuple[str, int, str]:
        """(arrêt du passage, copies possibles, raison de la réduction) : plus aucune place → arrêt ;
        moins de places que `copies` → on lance le nombre de places restantes."""
        (daily, daily_max), (active, active_max) = counters["daily"], counters["active"]
        if daily >= daily_max:
            return f"quota quotidien atteint ({daily}/{daily_max})", 0, ""
        if active >= active_max:
            return f"plus de place pour une exploration active ({active}/{active_max})", 0, ""
        if daily_max - daily < copies:
            return "", daily_max - daily, f"il n'en reste que {daily_max - daily} dans le quota quotidien"
        if active_max - active < copies:
            return "", active_max - active, f"{active_max - active} place(s) active(s) libre(s)"
        return "", copies, ""

    @staticmethod
    def _summary(launched: list[str], skipped: int, stop: str) -> str:
        parts = [f"{len(launched)} lancement(s)" + (" : " + ", ".join(launched) if launched else "")]
        parts.append(f"{skipped} planète(s) sautée(s)")
        if stop:
            parts.append(stop)
        return " ; ".join(parts)

    def _skip(self, planet: str, reason: str, *, failed: bool = False) -> None:
        self.bot.log(f"Exploration : {planet} sautée ({reason}).", event=True, kind="failure" if failed else "info")

    async def _launch(self, planet: str, breach: dict, s: dict) -> str | None:
        """Prépare et lance une vague d'exploration depuis la planète. None : planète sautée (il manque quelque chose)."""
        page = self.page
        await self._open_operations(s["method"])
        await self._select_planet(planet)
        await self._settle(planet)
        if not await self._fill_target(breach["address"]):
            self._skip(planet, f"cible {breach['address']} refusée par le jeu", failed=True)
            return None
        reason = await self._compose(s, planet)
        if reason:
            self._skip(planet, reason, failed=s["composition"] != "auto")
            return None
        if not await page.evaluate(UNITS_SUM_JS):
            self._skip(planet, "aucune unité sélectionnée", failed=True)
            return None
        if not await self._choose("Copies", s["copies"]):
            self._skip(planet, f"{s['copies']} copie(s) impossible(s) (places actives)")
            return None
        if not await self._choose("Durée nominale", s["duration"]):
            self._skip(planet, f"durée de {s['duration']} h indisponible", failed=True)
            return None
        go = page.get_by_role("button", name=LAUNCH_NAME)
        end = time.monotonic() + 4  # le bouton peut mettre un instant à s'activer après le choix des listes
        while time.monotonic() < end and not (await go.count() and await go.first.is_enabled()):
            await asyncio.sleep(0.3)
        if not await go.count() or not await go.first.is_enabled():
            state = await page.evaluate(LAUNCH_STATE_JS)
            seen = " ; ".join(state["buttons"] + state["facts"]) or "rien de lisible"
            present = bool(await go.count())
            why = "bouton « Lancer l'exploration » inactif" if present else "bouton « Lancer l'exploration » introuvable"
            self._skip(planet, f"{why} ; la page affiche : {seen}", failed=not present)
            return None
        before = await self._counters()
        await self._guard()
        await human.think(self.settings)
        await human.click(page, go.first, self.settings)
        sentence = f"{s['copies']} exploration(s) {METHODS[s['method']]} depuis {planet} vers {breach['address']}"
        await self._confirm(before, sentence)
        return sentence

    async def _compose(self, s: dict, planet: str) -> str:
        """Compose l'envoi (modèle du jeu, quantités du joueur ou quantités calculées). Renvoie "" ou la raison pour sauter la planète."""
        if s["composition"] == "auto":  # les copies d'abord : le stock utilisable par exploration en dépend
            if not await self._choose("Copies", s["copies"]):
                return f"{s['copies']} copie(s) impossible(s) (places actives)"
            return await auto_fill(self, s["auto_units"], s["copies"], planet)
        if s["composition"] == "model":
            return "" if await self._apply_model(s["model"]) else f"modèle « {s['model']} » introuvable"
        for name, qty in s["units"].items():
            field = self.page.get_by_label(f"Quantité {name}", exact=True)
            if not await field.count():
                return f"unité « {name} » absente"
            await self._guard()
            await human.click(self.page, field.first, self.settings)
            await field.first.fill(str(qty))
        return ""

    async def _fill_target(self, address: str) -> bool:
        """Tape la cible et attend que le jeu l'affiche validée. Une saisie perdue (formulaire redessiné juste après, supposé
        sur le vrai jeu le 08/11 pour un forage) est retapée une fois. Échec : `_target_debug` dit ce que montrait le champ."""
        page = self.page
        for attempt in range(TARGET_ATTEMPTS):
            if attempt:
                await asyncio.sleep(TARGET_RETRY_PAUSE_SECONDS)
            if not await page.evaluate(MARK_TARGET_JS, TARGET_ATTRIBUTE):
                raise GameUiError("champ Cible introuvable")
            try:
                target = page.locator(f"[{TARGET_ATTRIBUTE}]").first
                await self._guard()
                await human.click(page, target, self.settings)
                await target.fill(compact(address))
            finally:
                await page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)
            end = time.monotonic() + PAGE_WAIT_SECONDS / 2
            while time.monotonic() < end:
                if address in await page.evaluate(TARGET_SHOWN_JS):
                    return True
                await asyncio.sleep(0.25)
        value = await page.evaluate(TARGET_VALUE_JS)
        shown = await page.evaluate(TARGET_SHOWN_JS)
        self._target_debug = f"champ Cible « {value if value is not None else 'introuvable'} », affiché dessous : {', '.join(shown) or 'rien'}"
        return False

    async def _apply_model(self, name: str) -> bool:
        page = self.page
        await self._open_models_dialog()
        if not await page.evaluate(MARK_MODEL_JS, [norm(name), TARGET_ATTRIBUTE]):
            await self._close_models_dialog()
            return False
        try:
            await self._guard()
            await human.click(page, page.locator(f"[{TARGET_ATTRIBUTE}]").first, self.settings)
        finally:
            await page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)
        await asyncio.sleep(0.3)
        await self._close_models_dialog()  # le jeu la ferme d'habitude lui-même
        return True

    async def _choose(self, label: str, value: int) -> bool:
        select = self.page.get_by_label(label, exact=True)
        if not await select.count():
            raise GameUiError(f"liste « {label} » introuvable")
        options = await select.first.evaluate("(s) => [...s.options].map((o) => o.value)")
        if str(value) not in options:
            return False
        await self._guard()
        await select.first.select_option(str(value))
        return True

    async def _confirm(self, before: dict, sentence: str) -> None:
        """Le compteur quotidien doit monter après le clic ; sinon le lancement est « non confirmé »."""
        end = time.monotonic() + builder.CONFIRM_SECONDS
        while time.monotonic() < end:
            try:
                now = await self._counters()
            except GameUiError:
                now = None
            if now is not None and now["daily"][0] > before["daily"][0]:
                self._unconfirmed = 0
                self.bot.log(f"Exploration lancée : {sentence}.", event=True, kind="launch")
                return
            await asyncio.sleep(0.3)
        self._unconfirmed += 1
        self.bot.log(f"Clic sur « Lancer l'exploration » fait ({sentence}) mais le compteur n'a pas bougé.", "warn", event=True, kind="attention")
        if self._unconfirmed >= UNCONFIRMED_LIMIT:
            self.bot.scheduler.update(self.feature_id, {"enabled": False})
            self.bot.log("Exploration désactivée : deux lancements de suite non confirmés. Vérifiez à l'écran avant de la réactiver.", "error", event=True, kind="attention")
            raise Interrupted("désactivée après deux lancements non confirmés")

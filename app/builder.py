"""Construction de bâtiments : lit les pages Industrie / Infrastructures du jeu et clique sur « Améliorer ».

Un passage (`run_pass`) :
  pour chaque planète visée, dans l'ordre : ouvre la planète, lit les cartes des bâtiments de la liste, puis prend la
  PREMIÈRE ligne (ordre de priorité) dont le niveau actuel est sous le niveau cible et dont le bouton « Améliorer » est
  actif, clique UNE fois, et vérifie que les ressources ont été débitées. Au plus une construction par planète et par passage.

Minuteur par planète : le jeu affiche l'heure de fin de la file de chaque planète (« FILE D'ATTENTE (HH:MM:SS) », voir
queue_clock.py). Le bot la retient (`_states`) : aucun nouveau lancement avant cette heure, mais les dons restent possibles. L'ordonnanceur
repasse à la plus proche fin (`next_due`). Une planète qui ne peut pas payer reste sur le minuteur du joueur (`needs_loop`),
sauf si le bot lui a envoyé un transport : on repasse alors à l'arrivée de celui-ci.

Garde-fous : un seul clic par bâtiment tant que sa construction n'est pas censée être finie (durée lue sur la carte),
arrêt immédiat si le contrôle manuel s'active, et désactivation de la fonctionnalité après deux lancements de suite
dont le débit n'a pas pu être confirmé.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from playwright.async_api import Error as PlaywrightError

from . import hangars, human, interruptions, optimisation_pass
from .constructions import BUILDINGS, MODE_ORDER, mode_of
from .durations import parse_duration  # noqa: F401 - réexporté : d'autres modules l'importent d'ici
from .numbers import norm, parse_amount
from .diagnostics import disabled_reason
from .planets import GameUiError, Interrupted
from .planning import TIMEZONE
from .queue_clock import read_queue_end
from .transports import shortfall

CONFIRM_SECONDS = 8.0  # attente maximale du débit des ressources après le clic
CONFIRM_RATIO = 0.5  # le stock principal doit baisser d'au moins cette part du coût
RATE_PROBE_SECONDS = 0.8  # deux lectures des stocks avant le clic : la production continue pendant qu'on attend le débit
COOLDOWN_MARGIN = 1.1  # on attend la durée lue + 10 % avant de recliquer sur le même bâtiment
COOLDOWN_EXTRA_SECONDS = 30.0
UNCONFIRMED_LIMIT = 2  # lancements non confirmés de suite avant désactivation
QUEUE_WAIT_SECONDS = 5.0  # attente de la bannière « FILE D'ATTENTE » après le clic sur « Améliorer »
PLANET_SWITCH_SECONDS = 6.0
SETTLE_SECONDS = 10.0  # attente maximale que la page affiche les chiffres de la NOUVELLE planète
SETTLE_POLL_SECONDS = 0.4
UPGRADE_WAIT_SECONDS = 5.0  # attente de la carte du bâtiment visé avant de cliquer sur « Améliorer »
PLANET_BUTTON_LABEL = "Sélectionner la planète active"
PLANET_ENTRY_ATTRIBUTE = "data-bot-planet"
PLANET_LIST_WAIT_SECONDS = 3.0

# Quand l'entrée d'une planète manque : ce que la page montre (comptes seulement, aucun nom de planète).
DIAGNOSE_PLANET_LIST_JS = r"""
(wanted) => {
  const text = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\s+/g, ' ').trim();
  const COORD = /^[A-Z]\d{2} \d{2} \d{2}$/;
  const leaves = [...document.querySelectorAll('*')].filter((el) => el.children.length === 0 && text(el) !== '');
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const named = leaves.filter((el) => norm(text(el)) === wanted);
  const near = leaves.filter((el) => norm(text(el)).includes(wanted.slice(-5)));
  return { named: named.length, namedShown: named.filter(shown).length, nearShown: near.filter(shown).length,
           coordShown: leaves.filter((el) => COORD.test(text(el)) && shown(el)).length,
           selector: document.querySelectorAll('[aria-label="Sélectionner la planète active"]').length };
}
"""

# Entrée de la liste des planètes : le plus grand bloc visible (6 niveaux au plus) qui ne contient que les coordonnées de la
# planète voulue, hors du contenu de la page. Vrai jeu (20/11) : ce n'est plus un <button>, la balise n'a donc pas d'importance. Le sélecteur de la
# planète active (barre du haut) est écarté : il porte aussi son nom et ses coordonnées ; de même la liste « Vos colonies » (cible).
MARK_PLANET_ENTRY_JS = r"""
(args) => {
  const [wanted, attribute] = args;
  const text = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\s+/g, ' ').trim();
  const COORD = /^[A-Z]\d{2} \d{2} \d{2}$/;
  const leavesOf = (root) => [...root.querySelectorAll('*')].filter((el) => el.children.length === 0 && text(el) !== '');
  const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const leaf of leavesOf(document).filter((el) => norm(text(el)) === wanted)) {
    if (leaf.closest('[aria-label="Sélectionner la planète active"]')) continue;
    // Opérations › Transport : « Vos colonies » (data-testid « raid-target-planets-list ») liste aussi les planètes, mais un clic
    // y choisit la CIBLE de l'envoi ; il ne change pas la planète active.
    if (leaf.closest('[data-testid*="target"]')) continue;
    // Le contenu de la page (<main>) peut citer la planète sans être la liste : mouvements de flotte (Opérations), missions…
    // La liste déroulante du jeu est hors de <main> (relevé Asterion du 02/12) ; sans cette règle, le bot cliquait sur le mouvement.
    if (leaf.closest('main')) continue;
    let best = null;
    for (let node = leaf.parentElement, depth = 0; node && depth < 6; node = node.parentElement, depth++) {
      const leaves = leavesOf(node);
      if (leaves.filter((e) => COORD.test(text(e))).length !== 1 || leaves.length > 12) break;
      best = node;
    }
    if (best && shown(best)) { best.setAttribute(attribute, '1'); return true; }
  }
  return false;
}
"""
PAGE_PATHS = {"Industrie": "buildings", "Infrastructures": "facilities"}

# La fiche reste lisible quand le jeu remplace « Améliorer » par « File pleine ».
READ_CARDS_JS = r"""
() => {
  const text = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
  const out = [];
  for (const title of document.querySelectorAll('h3')) {
    let card = title.parentElement;
    let priced = null;
    while (card && card.querySelectorAll('h3').length === 1) {
      if (/Durée|File pleine|En construction|Améliorer/i.test(text(card))) break;
      if (!priced && [...card.querySelectorAll('*')].some(e => /^(Fer|Cristal|Éther)$/.test(text(e)))) priced = card;
      card = card.parentElement;
    }
    if (!card || card.querySelectorAll('h3').length !== 1) card = priced;
    if (!card) continue;
    const buttons = [...card.querySelectorAll('button')];
    const upgrade = buttons.find(b => text(b).toLowerCase() === 'améliorer');
    const leaves = [...card.querySelectorAll('*')].filter(e => !e.children.length && text(e)).map(text);
    const name = text(title);
    const badge = leaves.slice(0, leaves.indexOf(name)).join(' ');
    const level = /\bNiv\.\s*(\d+)/i.exec(leaves.join(' ')) || /(?:^|\s)(\d+)(?:\s*\+\s*\d+)?$/.exec(badge);
    const costs = {};
    let duration = '';
    const start = leaves.indexOf(name);
    for (let i = start + 1; i < leaves.length; i++) {
      if (['Fer', 'Cristal', 'Éther'].includes(leaves[i])) {
        // Vrai jeu (23/11) : sur une carte grisée, la ressource qui manque est suivie de « Ressources insuffisantes » avant sa valeur.
        let j = i + 1;
        while (j < leaves.length - 1 && /insuffisant/i.test(leaves[j])) j++;
        costs[leaves[i]] = leaves[j] || null;
      }
      else if (leaves[i].toLowerCase() === 'durée') duration = leaves[i + 1] || '';
    }
    out.push({ name, level: level ? Number(level[1]) : null, costs, duration, pending: Number(/\+\s*(\d+)$/.exec(badge)?.[1] || 0),
      disabled: !upgrade || upgrade.disabled, hasUpgrade: !!upgrade,
      busy: leaves.some(t => /^(file pleine|en construction)$/i.test(t)) });
  }
  return out;
}
"""

# Titres (h3) de toutes les cartes affichées, avec ou sans bouton « Améliorer » : sert à reconnaître l'onglet affiché.
CARD_TITLES_JS = "() => [...document.querySelectorAll('h3')].map((e) => (e.textContent || '').replace(/\\s+/g, ' ').trim())"

# Marque le bouton « Améliorer » de la carte dont le titre h3 correspond.
UPGRADE_MARK = "data-bot-upgrade"
MARK_UPGRADE_JS = """
([wanted, attribute]) => {
  const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\\s+/g, ' ').trim();
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const b of document.querySelectorAll('button')) {
    if (text(b).toLowerCase() !== 'améliorer' || !b.getClientRects().length) continue;
    let card = b;
    while (card.parentElement && card.querySelectorAll('h3').length !== 1) card = card.parentElement;
    const h3 = card.querySelector('h3');
    if (h3 && norm(text(h3)) === wanted) { b.setAttribute(attribute, '1'); return true; }
  }
  return false;
}
"""

# Le bandeau, la liste des planètes et les prix du chantier utilisent les mêmes libellés.
# Sans bandeau visible, laisser le stock inconnu plutôt que de retenir le prix du dernier modèle.
READ_STOCKS_JS = """
() => {
  const out = {};
  const excluded = 'article, [data-testid="ship-production-control"], [data-testid="planet-utility-scroll"]';
  for (const el of document.querySelectorAll('[aria-label]')) {
    const m = /^(FER|CRISTAL|ÉTHER)\\s*:\\s*(.+)$/i.exec(el.getAttribute('aria-label') || '');
    if (!m || el.closest(excluded) || !el.getClientRects().length) continue;
    out[m[1][0].toUpperCase() + m[1].slice(1).toLowerCase()] = m[2];
  }
  return out;
}
"""

def _amount(raw: str | None) -> float | None:
    try:
        return parse_amount(raw) if raw else None
    except ValueError:
        return None


def debit_seen(was: float, now: float, expected: float, rate: float = 0.0, elapsed: float = 0.0) -> bool:
    """Le stock a-t-il baissé de la dépense attendue, production comprise ?

    Un compte à forte production gagne plus de ressources en quelques secondes que n'en coûte un petit lancement : le stock
    affiché peut alors monter malgré le débit. On compare donc au stock « qu'il aurait eu » sans dépense."""
    produced = max(0.0, rate) * max(0.0, elapsed)
    return (was + produced) - now >= expected * CONFIRM_RATIO


class Card:
    """Une carte de bâtiment lue sur la page."""
    def __init__(self, raw: dict) -> None:
        self.name: str = raw["name"]
        self.level: int | None = raw["level"]
        self.pending: int = raw.get("pending", 0)
        self.reason: str = raw.get("reason", "bouton Améliorer grisé")
        self.has_upgrade: bool = raw.get("hasUpgrade", True)
        self.busy: bool = raw.get("busy", False)
        self.disabled: bool = bool(raw["disabled"])
        self.costs = {k: _amount(v) for k, v in raw["costs"].items()}
        self.duration_s = parse_duration(raw["duration"])


class ConstructionPass:
    def __init__(self, bot) -> None:
        self.bot = bot
        self._cooldown: dict[tuple[str, str], float] = {}  # (planète, bâtiment) → fin présumée de la construction
        self._unconfirmed = 0
        self._rates: dict[str, float] = {}  # production par seconde mesurée juste avant le dernier clic
        self._before_at = 0.0
        self._reached: dict[tuple[str, str], set[str]] = {}  # (bâtiment, planète de la ligne ou « ») → planètes (norm) où le niveau cible est atteint (passage en cours)
        self._last_planet: str | None = None  # dernière planète traitée et ce que la page affichait à la fin de son traitement
        self._last_sig: tuple | None = None
        self._labels = {b.id: b.label for b in BUILDINGS}
        self._pages = {b.id: b.page for b in BUILDINGS}
        # Planète → ce qu'on sait d'elle depuis sa dernière visite : {"end": fin de file (epoch), "wait": arrivée du transport
        # (epoch), "loop": vrai si elle attend des ressources sans transport en route (le minuteur du joueur sert de contrôle)}.
        self._states: dict[str, dict] = {}
        self._cap_warned: set[tuple[str, str]] = set()  # (planète, bâtiment) déjà signalés « hangar trop petit » (une phrase par blocage)
        self._cap_unread: set[str] = set()  # planètes dont la capacité des hangars n'a pas pu être lue (signalé une fois)

    # ------------------------------------------------------------------ accès à la page
    @property
    def page(self):
        page = self.bot._page
        if page is None or page.is_closed():
            raise GameUiError("le navigateur n'est pas disponible")
        return page

    @property
    def settings(self):
        return self.bot._settings

    async def _guard(self) -> None:
        reason = self.bot.supervisor.game_blocker()
        if reason:
            raise Interrupted(reason)
        await asyncio.sleep(0)

    async def _eval(self, script: str):
        await interruptions.dismiss(self.page)
        return await self.page.evaluate(script)

    async def _stocks(self) -> dict[str, float | None]:
        raw = await self._eval(READ_STOCKS_JS)
        return {k: _amount(v) for k, v in raw.items()}

    async def _blocked_card(self, planet: str, label: str, costs: dict, reason: str) -> None:
        # Lecture facultative : elle ne doit pas interrompre le traitement des autres lignes.
        try:
            stocks = {k: _amount(v) for k, v in (await self.page.evaluate(READ_STOCKS_JS)).items()}
        except (PlaywrightError, GameUiError, Interrupted):
            stocks = {}
        self.bot.log(f"{label} sur {planet} — {disabled_reason(costs, stocks, reason)}.", event=True)

    async def _stocks_timed(self) -> tuple[dict[str, float | None], dict[str, float], float]:
        """Stocks juste avant un clic, avec la production par seconde de chaque ressource et l'heure de la lecture."""
        first = await self._stocks()
        t0 = time.monotonic()
        await asyncio.sleep(RATE_PROBE_SECONDS)
        now = await self._stocks()
        t1 = time.monotonic()
        rates = {k: (now[k] - first[k]) / (t1 - t0) for k in now if now.get(k) is not None and first.get(k) is not None}
        return now, rates, t1

    def _stock_note(self, key: str, was: float | None, expected: float) -> str:
        """Chiffres du contrôle de débit pour le journal (aucune donnée personnelle) : de quoi comprendre un refus."""
        rate = self._rates.get(key, 0.0)
        return f"{key} avant {was:.0f}, dépense attendue {expected:.0f}, production mesurée {rate:.0f}/s"

    async def _read_cards(self) -> dict[str, Card]:
        return {norm(r["name"]): Card(r) for r in await self._eval(READ_CARDS_JS)}

    # ------------------------------------------------------------------ navigation
    async def _open_page(self, tab: str) -> None:
        """Ouvre Industrie ou Infrastructures (adresse /buildings ou /facilities)."""
        wanted = PAGE_PATHS[tab]
        page = self.page
        path = page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        if path == wanted:
            return
        await self._guard()
        if path in PAGE_PATHS.values():  # déjà dans la zone : un clic sur l'onglet suffit (la planète est conservée)
            tab_button = page.get_by_role("tab", name=tab, exact=True)
            if not await tab_button.count():
                raise GameUiError(f"onglet « {tab} » introuvable")
            await human.click(page, tab_button.first, self.settings)
        else:
            root = page.url.split("/game/")[0] + "/game/" + page.url.split("/game/")[1].split("/")[0]
            await page.goto(f"{root}/{wanted}", wait_until="domcontentloaded", timeout=30_000)
        # Vu sur le vrai jeu : après un clic d'onglet, les cartes de l'ANCIEN onglet restent un instant affichées. On attend
        # donc qu'un bâtiment de l'onglet voulu soit à l'écran (Industrie et Infrastructures n'ont aucun bâtiment en commun).
        # On lit le titre de TOUTES les cartes : sur une planète sans aucun bouton « Améliorer » (construction en cours…),
        # l'onglet doit être reconnu quand même (vrai jeu, 08/11).
        expected = {norm(b.label) for b in BUILDINGS if b.page == tab}
        for _ in range(40):
            if any(norm(title) in expected for title in await self._eval(CARD_TITLES_JS)):
                return
            await asyncio.sleep(0.25)
        raise GameUiError(f"la page « {tab} » ne s'affiche pas")

    async def _goto(self, path: str) -> None:
        """Ouvre une page de la partie par son adresse (ex. « galaxy », « operations?… »)."""
        page = self.page
        await self._guard()
        root = page.url.split("/game/")[0] + "/game/" + page.url.split("/game/")[1].split("/")[0]
        await page.goto(f"{root}/{path}", wait_until="domcontentloaded", timeout=30_000)

    async def _click_named(self, name: str) -> None:
        button = self.page.get_by_role("button", name=name, exact=True)
        if not await button.count():
            raise GameUiError(f"bouton « {name} » introuvable")
        await self._guard()
        await human.click(self.page, button.first, self.settings)

    async def _current_planet(self) -> str:
        button = self.page.get_by_role("button", name=PLANET_BUTTON_LABEL).first
        if not await button.count():
            raise GameUiError("sélecteur de planète introuvable")
        return await button.evaluate(
            "b => { const l = [...b.querySelectorAll('*')].filter((e) => !e.children.length && e.textContent.trim()); return l.length ? l[0].textContent.trim() : ''; }"
        )

    async def _diagnose_planet_list(self, name: str) -> str:
        try:
            info = await self.page.evaluate(DIAGNOSE_PLANET_LIST_JS, norm(name))
        except Exception:  # noqa: BLE001 - le diagnostic ne doit jamais masquer l'erreur d'origine
            return "diagnostic indisponible"
        return (f"nom trouvé {info['named']} fois dont {info['namedShown']} visible(s), {info['nearShown']} texte(s) voisin(s) visible(s), "
                f"{info['coordShown']} coordonnées visibles, {info['selector']} sélecteur(s) de planète")

    async def _planet_entry_shown(self, name: str, wait: float) -> bool:
        """L'entrée de la planète est-elle visible dans la liste (et marquée pour le clic) ? Attend jusqu'à `wait` secondes."""
        end = time.monotonic() + wait
        while True:
            if await self.page.evaluate(MARK_PLANET_ENTRY_JS, [norm(name), PLANET_ENTRY_ATTRIBUTE]):
                return True
            if time.monotonic() >= end:
                return False
            await asyncio.sleep(0.25)

    async def _select_planet(self, name: str) -> None:
        if norm(await self._current_planet()) == norm(name):
            return
        await self._guard()
        page = self.page
        if not await self._planet_entry_shown(name, 0.0):  # la liste est peut-être déjà ouverte : un clic de plus la refermerait
            await human.click(page, page.get_by_role("button", name=PLANET_BUTTON_LABEL).first, self.settings)
            if not await self._planet_entry_shown(name, PLANET_LIST_WAIT_SECONDS):
                # toujours rien : le clic a pu la refermer (ouverte entre-temps) ou ne pas prendre ; un second essai, puis on dit ce qu'on voit
                await human.click(page, page.get_by_role("button", name=PLANET_BUTTON_LABEL).first, self.settings)
                if not await self._planet_entry_shown(name, PLANET_LIST_WAIT_SECONDS):
                    raise GameUiError(f"planète « {name} » absente de la liste ({await self._diagnose_planet_list(name)})")
        target = page.locator(f"[{PLANET_ENTRY_ATTRIBUTE}]").first
        try:
            await human.click(page, target, self.settings)  # masquée par la barre du bas (écran bas) : human.click passe au clavier
        finally:
            await page.evaluate("(a) => document.querySelectorAll('[' + a + ']').forEach((e) => e.removeAttribute(a))", PLANET_ENTRY_ATTRIBUTE)
        end = time.monotonic() + PLANET_SWITCH_SECONDS
        while time.monotonic() < end:
            if norm(await self._current_planet()) == norm(name):
                await asyncio.sleep(0.3)
                return
            await asyncio.sleep(0.25)
        raise GameUiError(f"le changement vers la planète « {name} » n'a pas abouti (la page affiche « {await self._current_planet()} »)")

    # ------------------------------------------------------------------ chiffres de la bonne planète
    async def _signature(self, read=None) -> tuple:
        """Ce que la page affiche : les stocks, plus (selon la page) les effectifs ou niveaux lus par `read`."""
        stocks = await self._stocks()
        return (tuple(sorted(stocks.items())), await read() if read else ())

    async def _settle(self, planet: str, read=None) -> None:
        """Après un changement de planète : attend deux lectures identiques de la page, différentes de celles de la planète
        précédente (sinon la page affiche encore l'ancienne planète). Échec → GameUiError : rien n'est cliqué."""
        previous = self._last_sig if self._last_planet not in (None, planet) else None
        end = time.monotonic() + SETTLE_SECONDS
        last = None
        while time.monotonic() < end:
            signature = await self._signature(read)
            if signature == last and signature != previous:
                return
            last = signature
            await asyncio.sleep(SETTLE_POLL_SECONDS)
        raise GameUiError(f"les chiffres affichés pour « {planet} » ne sont pas stables ou sont ceux de la planète précédente, rien n'a été fait")

    async def _remember(self, planet: str, read=None) -> None:
        """Note ce que la page affiche une fois la planète traitée, pour détecter une page pas encore rafraîchie ensuite."""
        self._last_planet, self._last_sig = planet, await self._signature(read)

    # ------------------------------------------------------------------ sécurité des hangars (GRAZI-262)
    async def _capacities(self, planet: str) -> dict[str, float] | None:
        """Capacité de chaque hangar de la planète, lue dans la liste des planètes du jeu ; None si elle n'est pas lisible
        (la sécurité ne bloque alors rien : on ne devine pas, et on le dit une fois dans le journal)."""
        try:
            caps = hangars.capacities_of(await self.page.evaluate(hangars.READ_CAPACITIES_JS), planet)
        except Exception as exc:  # noqa: BLE001 - un relevé qui échoue ne doit pas arrêter les constructions
            caps, why = None, f" ({type(exc).__name__})"
        else:
            why = ""
        if caps is None and planet not in self._cap_unread:
            self._cap_unread.add(planet)
            self.bot.log(f"Constructions : capacité des hangars illisible sur {planet}{why}, la sécurité des hangars ne bloque rien ici.", "warn", event=True)
        elif caps is not None:
            self._cap_unread.discard(planet)
        return caps

    def _hangar_block(self, planet: str, label: str, card: Card, caps: dict[str, float] | None) -> bool:
        """Vrai si un hangar de la planète ne peut pas contenir le coût de la carte : ni transport ni lancement (une phrase au journal)."""
        key = (planet, label)
        blocked = hangars.too_small(card.costs, caps) if caps else {}
        if not blocked:
            self._cap_warned.discard(key)
            return False
        if key not in self._cap_warned:
            self._cap_warned.add(key)
            self.bot.log(f"Construction non lancée, aucun transport : {label} niveau {(card.level or 0) + 1} sur {planet} — "
                         f"{hangars.describe(blocked)}.", "warn", event=True, kind="attention")
        return True

    # ------------------------------------------------------------------ lancement
    async def _upgrade(self, label: str) -> None:
        """Clique sur « Améliorer » de la carte du bâtiment, repérée de la même façon que la lecture des cartes
        (bouton « Améliorer » → carte au titre h3 unique) : ce qui a été lu est bien ce qui est cliqué."""
        page = self.page
        end = time.monotonic() + UPGRADE_WAIT_SECONDS  # la carte peut s'afficher un instant après le changement d'onglet
        while not await page.evaluate(MARK_UPGRADE_JS, [norm(label), UPGRADE_MARK]):
            if time.monotonic() >= end:
                shown = ", ".join(sorted(c["name"] for c in await self._eval(READ_CARDS_JS))) or "aucune"
                raise GameUiError(f"bouton « Améliorer » de {label} introuvable (cartes affichées : {shown})")
            await asyncio.sleep(0.25)
        try:
            await self._guard()
            await human.click(page, page.locator(f"[{UPGRADE_MARK}]").first, self.settings)
        finally:
            await page.evaluate("(a) => document.querySelectorAll('[' + a + ']').forEach((e) => e.removeAttribute(a))", UPGRADE_MARK)

    async def _debited(self, before: dict, card: Card) -> bool:
        """Le plus gros coût de la carte doit avoir baissé dans l'en-tête (la production seule ne l'explique pas)."""
        costs = {k: v for k, v in card.costs.items() if v}
        if not costs:
            return False
        key = max(costs, key=lambda k: costs[k])
        if before.get(key) is None:
            return False
        end = time.monotonic() + CONFIRM_SECONDS
        while time.monotonic() < end:
            now = (await self._stocks()).get(key)
            if now is not None and before[key] - now >= costs[key] * CONFIRM_RATIO:
                return True
            await asyncio.sleep(0.3)
        return False

    # ------------------------------------------------------------------ un passage
    def _targets(self, settings: dict) -> list[str]:
        if settings["planets"]:  # planètes cochées ; vide = toutes
            return list(settings["planets"])
        names = [p["name"] for p in self.bot.supervisor.scanned_planets]
        return names or self.bot.supervisor.prefs.get()["catalog"]["planets"]

    async def run_pass(self) -> str:
        if optimisation_pass.automatic(self.bot, "constructions"):
            return await optimisation_pass.run(self.bot, "constructions")
        settings = self.bot.constructions.get()
        queue = settings["queue"]
        if not queue:
            self.bot.transporter.begin({})
            return "aucune ligne de construction réglée, rien à faire"
        targets = self._targets(settings)
        if not targets:
            return "aucune planète connue : lancez un scan des planètes (Réglages › Compte et univers)"
        return await self._run_list(settings, targets)

    async def _run_list(self, settings: dict, targets: list[str]) -> str:
        queue = settings["queue"]
        known = {norm(p["name"]) for p in self.bot.supervisor.scanned_planets} or {norm(t) for t in targets}
        planets = self._with_own_planets(targets, queue, known)  # + les planètes qui n'ont que des lignes à elles
        ignored = sorted({ln["planet"] for ln in queue if ln.get("planet") and norm(ln["planet"]) not in known and norm(ln["planet"]) not in {norm(t) for t in targets}})
        if ignored:
            self.bot.log(f"Constructions : planète(s) inconnue(s) du scan, lignes ignorées : {', '.join(ignored)}.", "warn", event=True)
        lines = {planet: self._lines_for(planet, queue, targets) for planet in planets}
        launched: list[str] = []
        waiting = skipped = busy = 0
        self._reached = {}
        self._states = {p: st for p, st in self._states.items() if p in lines and lines[p]}  # planète retirée des réglages : oubliée
        try:
            fresh = await self._refresh_inventory()
            self.bot.transporter.begin(lines, fresh)
            satisfied = self._satisfied(lines, fresh)
            for planet in planets:
                mine = lines[planet]
                if not mine or optimisation_pass.list_paused(self.bot, "constructions", planet):
                    continue
                if planet in satisfied:  # tout ce qui est demandé y est déjà au niveau : inutile de la visiter
                    self.bot.transporter.release(planet)
                    self._mark_reached(planet, mine)
                    self._states.pop(planet, None)
                    skipped += 1
                    continue
                if self._occupied(planet):  # fin de file (ou arrivée du transport) connue et pas encore là : inutile de la visiter
                    busy += 1
                    continue
                outcome = await self._planet(planet, mine, strict=mode_of(settings.get("modes", {}), planet) == MODE_ORDER)
                # Un ravitaillement peut laisser la page sur la dernière donneuse.
                await self._remember(await self._current_planet())
                if outcome is None:
                    waiting += 1
                else:
                    launched.append(outcome)
        except Interrupted as exc:
            return self._summary(launched, waiting, f"interrompu ({exc})", skipped, busy)
        except GameUiError as exc:
            self.bot.log(f"Constructions : {exc}.", "warn", event=True, kind="failure")
            return self._summary(launched, waiting, f"arrêté ({exc})", skipped, busy)
        self._drop_reached(queue, targets)
        return self._summary(launched, waiting, "", skipped, busy)

    # ------------------------------------------------------------------ minuteur par planète
    def _note(self, planet: str, *, end: float | None = None, wait: float | None = None, loop: bool = False) -> None:
        """Retient ce qu'on sait d'une planète après sa visite (aucun des trois : rien à attendre, état oublié)."""
        if end is None and wait is None and not loop:
            self._states.pop(planet, None)
        else:
            self._states[planet] = {"end": end, "wait": wait, "loop": loop}

    def _occupied(self, planet: str) -> bool:
        st, now = self._states.get(planet), time.time()
        return bool(st) and any(st[k] is not None and st[k] > now for k in ("end", "wait"))

    def next_due(self) -> float | None:
        """Heure (epoch) du prochain événement utile : la plus proche fin de file ou arrivée de transport. None : rien de connu."""
        now = time.time()
        times = [t for st in self._states.values() for t in (st["end"], st["wait"]) if t is not None and t > now]
        return min(times) if times else None

    def needs_loop(self) -> bool:
        """Vrai si une planète attend des ressources sans transport en route : le minuteur du joueur sert alors de contrôle."""
        if optimisation_pass.automatic(self.bot, "constructions"):
            return any(not self._occupied(p["name"]) for p in self.bot.supervisor.scanned_planets)
        return any(st["loop"] for st in self._states.values())

    async def _learn_end(self, planet: str, sentence: str, estimate: float) -> None:
        """Le chantier est payé. Seule l'heure de fin reste à préciser."""
        limit = time.monotonic() + QUEUE_WAIT_SECONDS
        end = None
        try:
            while (end := await read_queue_end(self.page)) is None and time.monotonic() < limit:
                await asyncio.sleep(0.4)
            if end is not None:
                self._note(planet, end=end)
        finally:
            label = "fin à" if end is not None else "fin estimée à"
            hour = datetime.fromtimestamp(end or estimate, TIMEZONE)
            self.bot.log(f"Construction lancée : {sentence} ({label} {hour:%H:%M:%S}).", event=True, kind="launch")

    async def _refresh_inventory(self) -> list[dict] | None:
        """Relève l'inventaire de l'empire (une seule page) : tableau de l'onglet Constructions, et choix des planètes à visiter.
        Un échec de ce relevé n'arrête pas les constructions : il est noté dans l'inventaire (None) et toutes les planètes
        sont visitées comme avant."""
        reader = getattr(self.bot, "inventory_reader", None)
        return await reader.update("passage") if reader is not None else None

    @staticmethod
    def _key(line: dict) -> tuple[str, str]:
        """Identité d'une ligne : bâtiment + planète (« » : toutes les planètes visées)."""
        return line["building"], line.get("planet", "")

    @staticmethod
    def _with_own_planets(targets: list[str], queue: list[dict], known: set[str]) -> list[str]:
        """Planètes à parcourir : les planètes visées, puis celles qui n'apparaissent que dans une ligne à elles ET que le scan
        connaît (une planète disparue ou renommée ferait échouer le changement de planète et arrêterait tout le passage)."""
        names = list(targets)
        seen = {norm(n) for n in names}
        for line in queue:
            own = line.get("planet")
            if own and norm(own) not in seen and norm(own) in known:
                seen.add(norm(own))
                names.append(own)
        return names

    @staticmethod
    def _lines_for(planet: str, queue: list[dict], targets: list[str]) -> list[dict]:
        """Lignes de la liste qui valent pour cette planète, dans l'ordre de la liste (= priorité). La ligne propre à une planète
        l'emporte sur la ligne « toutes les planètes » du même bâtiment ; celle-ci ne vaut que pour les planètes visées."""
        key = norm(planet)
        own = {ln["building"] for ln in queue if ln.get("planet") and norm(ln["planet"]) == key}
        targeted = key in {norm(t) for t in targets}
        return [ln for ln in queue if (norm(ln["planet"]) == key if ln.get("planet") else targeted and ln["building"] not in own)]

    def _mark_reached(self, planet: str, lines: list[dict]) -> None:
        for line in lines:
            self._reached.setdefault(self._key(line), set()).add(norm(planet))

    @staticmethod
    def _satisfied(lines: dict[str, list[dict]], fresh: list[dict] | None) -> set[str]:
        """Planètes dont le relevé de CE passage montre, pour chacune de leurs lignes, un niveau lu et déjà au niveau cible.
        Planète sans ligne, absente du relevé, bâtiment non lu ou relevé échoué : pas de saut (jamais de décision sur de vieilles données)."""
        levels = {norm(p["name"]): p["levels"] for p in fresh or []}
        return {
            planet for planet, mine in lines.items()
            if mine and levels.get(norm(planet)) and all(levels[norm(planet)].get(ln["building"], -1) >= ln["level"] for ln in mine)
        }

    def _drop_reached(self, queue: list[dict], targets: list[str]) -> None:
        """Retire de la liste les lignes dont le niveau cible est atteint (passage complet seulement) : sur sa planète pour une ligne
        propre à une planète ; sur TOUTES les planètes visées qui n'ont pas leur propre ligne de ce bâtiment pour une ligne commune."""
        finished = []
        for line in queue:
            if line.get("planet"):
                common = next((o for o in queue if o["building"] == line["building"] and not o.get("planet")), None)
                if common and common["level"] > line["level"]:
                    continue  # plafond propre à la planète, sous la ligne commune : le retirer ferait remonter la planète jusqu'à la ligne commune
                scope = {norm(line["planet"])}
            else:
                own = {norm(o["planet"]) for o in queue if o.get("planet") and o["building"] == line["building"]}
                scope = {norm(t) for t in targets} - own
            if scope and scope <= self._reached.get(self._key(line), set()):  # une ligne commune sans plus aucune planète n'est pas supprimée
                finished.append((line["building"], line.get("planet", ""), line["level"]))
        for building, planet, level in self.bot.constructions.drop(finished):
            where = planet or "toutes les planètes visées"
            self.bot.log(f"Construction : {self._labels[building]} a atteint le niveau {level} sur {where}, ligne retirée de la liste.", event=True, kind="launch")

    @staticmethod
    def _summary(launched: list[str], waiting: int, stop: str, skipped: int = 0, busy: int = 0) -> str:
        parts = [f"{len(launched)} construction(s) lancée(s)" + (" : " + ", ".join(launched) if launched else "")]
        parts.append(f"{waiting} planète(s) sans rien à lancer")
        if busy:
            parts.append(f"{busy} planète(s) occupée(s) jusqu'à la fin de leur file")
        if skipped:
            parts.append(f"{skipped} planète(s) déjà au niveau (d'après l'inventaire)")
        if stop:
            parts.append(stop)
        return " ; ".join(parts)

    async def _construction_cards(self, planet: str, queue: list[dict]) -> tuple[float | None, dict]:
        tabs = list(dict.fromkeys(self._pages[row["building"]] for row in queue)) or ["Industrie"]
        await self._open_page(tabs[0])
        await self._select_planet(planet)
        await self._settle(planet)
        end = await read_queue_end(self.page)
        cards = {}
        for tab in tabs:
            await self._open_page(tab)
            if await self._left_planet(planet):
                raise GameUiError(f"planète inattendue dans {tab}, lecture de {planet} annulée")
            cards.update({key: (tab, card) for key, card in (await self._read_cards()).items()})
        return end, cards

    def _pending_lines(self, planet: str, queue: list[dict], cards: dict) -> list[dict]:
        for line in queue:  # lignes déjà atteintes sur cette planète (retirées en fin de passage si c'est vrai partout)
            seen = cards.get(norm(self._labels[line["building"]]))
            if not line.get("pilot") and seen is not None and seen[1].level is not None and seen[1].level >= line["level"]:
                self._mark_reached(planet, [line])
        booking = self.bot.transporter.bookings.get(planet)
        if booking:
            reserved = cards.get(norm(self._labels[booking[0]]))
            if reserved and (reserved[1].level or 0) >= booking[1]:
                self.bot.transporter.release(planet)
            else:
                queue = [line for line in queue if line["building"] == booking[0]]
        return queue

    async def _planet(self, planet: str, queue: list[dict], after_transport: bool = False, strict: bool = False) -> str | None:
        """Retourne « Mine de Fer niveau 41 sur Egide » si une construction est lancée, sinon None.
        `strict` (mode « ordre de la liste ») : si la première ligne à faire n'est pas payable, on n'en lance pas une autre."""
        end, cards = await self._construction_cards(planet, queue)
        queue = self._pending_lines(planet, queue, cards)
        if end is not None and end > time.time():  # file pleine : rien à lancer avant sa fin
            self._note(planet, end=end)
            return None
        if any(card.busy for _, card in cards.values()):
            self.bot.log(f"Construction sur {planet} — file occupée, heure de fin illisible.", event=True)
            self._note(planet, loop=True)
            return None
        return await self._choose(planet, queue, cards, after_transport, strict)

    async def _choose(self, planet: str, queue: list[dict], cards: dict, after_transport: bool, strict: bool) -> str | None:
        lacking, cooled = False, 0.0
        caps = await self._capacities(planet)  # lu une fois par visite : la capacité ne change qu'en améliorant un hangar
        for line in queue:  # ordre de la liste = priorité
            label = self._labels[line["building"]]
            found = cards.get(norm(label))
            if found is None:
                self.bot.log(f"Construction sur {planet} — carte {label} introuvable.", event=True)
                continue
            tab, card = found
            if card.level is None:
                self.bot.log(f"{label} sur {planet} — niveau illisible.", event=True)
            if card.level is None or card.level >= line["level"]:
                continue
            if not card.has_upgrade:
                self.bot.log(f"Construction sur {planet} — {label} sans bouton Améliorer.", event=True)
                if strict:
                    break
                continue
            cool = self._cooldown.get((planet, line["building"]), 0.0)
            if cool > time.monotonic():
                cooled = max(cooled, time.time() + cool - time.monotonic())  # fin estimée, faute de bannière lue
                continue
            if self._hangar_block(planet, label, card, caps):  # hangar trop petit : le coût ne tiendrait jamais, rien ne part
                lacking = True
                if strict:
                    break
                continue
            if card.disabled:
                lacking = True
                if after_transport or line.get("pilot"):
                    reason = card.reason if line.get("pilot") else "Améliorer encore grisé après retour sur la planète"
                    await self._blocked_card(planet, label, card.costs, reason)
                else:
                    arrived = await self._supplied(planet, label, card, line["building"])
                    if self.bot.transporter.arrival(planet):
                        self._note_unlaunched(planet, True, 0)
                        return None
                    # Après l'envoi, revenir sur la cible pour ne pas améliorer la donneuse.
                    if arrived or await self._left_planet(planet):
                        return await self._planet(planet, queue, after_transport=True, strict=strict)  # on revient, on relit
                if strict:
                    break  # on attend les ressources de cette ligne : les suivantes ne passent pas devant
                continue
            return await self._launch(planet, label, line, tab, card)
        self._note_unlaunched(planet, lacking, cooled)
        return None

    def _note_unlaunched(self, planet: str, lacking: bool, cooled: float) -> None:
        """Rien n'a été lancé sur la planète : qu'attend-elle ? Des ressources (transport en route → son arrivée, sinon le minuteur
        du joueur), la fin d'une construction estimée, ou rien du tout."""
        if lacking:
            arrival = self.bot.transporter.arrival(planet)
            self._note(planet, wait=arrival, loop=arrival is None)
        else:
            self._note(planet, end=cooled or None)

    async def _left_planet(self, planet: str) -> bool:
        """Le jeu affiche-t-il une autre planète que celle qu'on traite (après un transport depuis une donneuse) ?"""
        return norm(await self._current_planet()) != norm(planet)

    async def _supplied(self, planet: str, label: str, card: Card, building: str) -> bool:
        """Option « transporter les ressources manquantes » : envoie ce qui manque à cet instant pour payer la carte.
        Vrai si des ressources sont arrivées tout de suite (Piliers) et que la construction peut être retentée."""
        enabled = self.bot.transports.get()["enabled"]
        if not enabled or self.bot.transporter.cooling(planet):
            why = "transport désactivé" if not enabled else "délai entre deux transports en cours"
            await self._blocked_card(planet, label, card.costs, f"Améliorer grisé, {why}")
            return False
        stocks = await self._stocks()
        if not card.costs or any(v is None or stocks.get(k) is None for k, v in card.costs.items()):
            why = disabled_reason(card.costs, stocks, "coût incomplet")
            self.bot.log(f"{label} sur {planet} — {why}.", event=True)
            return False
        missing = shortfall(card.costs, stocks)
        if not missing:
            self.bot.log(f"{label} sur {planet} — Améliorer grisé malgré les stocks affichés suffisants, cause inconnue.", event=True)
            return False  # grisé pour une autre raison (construction en cours, énergie…) : rien à transporter
        self.bot.log(f"Transport : il manque {', '.join(f'{round(v)} {k}' for k, v in missing.items())} pour {label} sur {planet}.", event=True)
        level = (card.level or 0) + 1
        result = await self.bot.transporter.supply(planet, missing, f"{label} niveau {level}", objective=(building, level))
        if result["sent"] and not result["instant"]:
            self.bot.log(f"Transport en route vers {planet} : la construction sera retentée au prochain passage.", event=True)
        elif not result["sent"]:
            self.bot.log(f"Transport : rien n'a pu être envoyé vers {planet}" + (f" ({result['note']})" if result["note"] else "") + ".",
                         "warn", event=True, transport={**result["details"], "reason": result["note"].split(" ; ", 1)[0]})
        return result["instant"]

    async def _launch(self, planet: str, label: str, line: dict, tab: str, card: Card) -> str:
        await self._open_page(tab)
        if await self._left_planet(planet):  # dernier garde-fou : jamais de dépense sur une planète qui n'est pas la bonne
            raise GameUiError(f"la page affiche « {await self._current_planet()} » au lieu de « {planet} », rien n'a été cliqué")
        before = await self._stocks()
        await human.think(self.settings)
        if pilot := line.get("pilot"):
            await pilot.verify(self)
        elif optimisation_pass.list_paused(self.bot, "constructions", planet):
            raise Interrupted("priorités modifiées")
        await self._upgrade(label)
        self.bot.transporter.forget_offer(planet)
        # Un seul clic par bâtiment tant que la construction n'est pas censée être finie.
        wait = (card.duration_s or 3600.0) * COOLDOWN_MARGIN + COOLDOWN_EXTRA_SECONDS
        self._cooldown[(planet, line["building"])] = time.monotonic() + wait
        estimate = time.time() + wait
        self._note(planet, end=estimate)
        sentence = f"{label} niveau {(card.level or 0) + 1} sur {planet}"
        if await self._debited(before, card):
            self._unconfirmed = 0
            if pilot:
                pilot.record_debit(self.bot, sentence)
            self.bot.transporter.release(planet)
            await self._learn_end(planet, sentence, estimate)
        else:
            self._unconfirmed += 1
            self.bot.log(f"Clic sur « Améliorer » fait ({sentence}) mais le débit des ressources n'a pas été constaté.", "warn", event=True, kind="attention")
            if self._unconfirmed >= UNCONFIRMED_LIMIT:
                optimisation_pass.suspend(self.bot, "constructions")
                self.bot.log("Constructions désactivées : deux lancements de suite non confirmés. Vérifiez à l'écran avant de les réactiver.", "error", event=True, kind="attention")
                raise Interrupted("désactivées après deux lancements non confirmés")
        return sentence

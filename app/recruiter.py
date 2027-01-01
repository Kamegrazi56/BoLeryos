"""Recrutement de population : lit la page Population du jeu (onglets Assaut / Logistique / Administration) et clique sur « Recruter ».

Un passage (`run_pass`) parcourt les planètes (toutes celles du scan) ; sur chacune, il applique les lignes de la liste qui la
concernent, dans l'ordre de priorité, UNE SEULE ligne par population (la première de la liste qui s'applique). Pour chaque ligne :
  - « fixed » : recrute N unités ; « max » : clique sur MAX (à chaque passage, ou une seule fois par planète si `repeat` est faux) ; « target » : recrute ce qui manque pour atteindre l'effectif voulu ;
  - le bot clique d'abord sur MAX pour connaître le maximum payable selon le jeu, puis ne demande jamais plus que ce maximum
    (quantité = minimum entre ce qui est voulu et ce qui est payable ; rien si l'on ne peut pas payer une seule unité).
Les populations sont indépendantes : chaque ligne a son mode, sa quantité et sa planète.

Garde-fous : pas de nouveau recrutement d'une population tant que la précédente est en file d'attente (file lue sur la page, sinon
durée estimée), arrêt immédiat si le contrôle manuel s'active, et désactivation de la fonctionnalité après deux recrutements de
suite dont le débit n'a pas pu être constaté.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

from . import builder, human, optimisation_pass
from .dialogs import click_launch
from .builder import COOLDOWN_EXTRA_SECONDS, COOLDOWN_MARGIN, UNCONFIRMED_LIMIT, ConstructionPass, parse_duration
from .numbers import norm, parse_amount
from .planets import GameUiError, Interrupted
from .populations import POPULATIONS, where

TAB_SWITCH_SECONDS = 8.0
TARGET_ATTRIBUTE = "data-bot-target"
UNVERIFIABLE_WAIT_SECONDS = 6.0  # débit invisible : le jeu met ~3 s (« Validation par le serveur ») avant d'afficher l'effectif à jour
COST_KEYS = {"F": "Fer", "C": "Cristal", "E": "Éther"}

_PRELUDE_JS = """
const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
const leaves = (root) => [...root.querySelectorAll('*')].filter((e) => e.children.length === 0 && text(e) !== '');
const HEADINGS = 'h1, h2, h3, h4, h5, h6';
// Une carte = le plus petit bloc qui contient un titre ET un seul champ de quantité (le Soldat, automatique, n'en a pas).
function popCards() {
  const out = [];
  const seen = new Set();
  for (const h of document.querySelectorAll('main ' + HEADINGS.split(', ').join(', main '))) {
    let card = h.parentElement;
    while (card && card.tagName !== 'MAIN' && !card.querySelector('input[type=number]')) card = card.parentElement;
    if (!card || card.tagName === 'MAIN' || seen.has(card)) continue;
    if (card.querySelectorAll('input[type=number]').length !== 1 || card.querySelectorAll(HEADINGS).length !== 1) continue;
    seen.add(card);
    out.push([h, card]);
  }
  return out;
}
const buttonLabel = (b) => b.getAttribute('aria-label') || text(b);
"""

# Cartes de la page : pastille d'effectif AVANT le titre, coûts « F: … / C: … / E: … » (par unité), durée d'une unité, champ de
# quantité, boutons MAX et « Recruter » ; file d'attente = `queue-operation-units` (« nom », « xN »).
_READ_CARDS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const DURATION = /^(?:\\d+(?:[.,]\\d+)?\\s*[jdhms]\\s*)+$/i;
  const queue = {};
  const boxes = new Set();
  document.querySelectorAll('[data-testid="queue-operation-units"]').forEach((q) => {
    // Vrai jeu (20/11) : ce bloc ne porte plus que le titre « Production d'unités » ; les lignes « nom xN » sont dans son
    // parent. On remonte donc jusqu'au premier bloc qui contient un « xN ».
    let box = q;
    for (let d = 0; d < 4 && box.parentElement && !leaves(box).some((e) => /^x\\d+$/i.test(text(e))); d++) box = box.parentElement;
    if (boxes.has(box)) return;
    boxes.add(box);
    const ls = leaves(box).map(text);
    ls.forEach((t, i) => {
      const m = t.match(/^x(\\d+)$/i);
      if (m && i > 0) queue[ls[i - 1]] = (queue[ls[i - 1]] || 0) + parseInt(m[1], 10);
    });
  });
  const cards = popCards().map(([h, card]) => {
    const ls = leaves(card);
    const at = ls.findIndex((e) => h.contains(e));
    let owned = null;
    for (let i = at - 1; i >= 0; i--) { const t = text(ls[i]); if (/^[\\d\\s\\u00a0\\u202f]+$/.test(t)) { owned = t; break; } }
    const costs = {};
    let firstCost = -1;
    const LABELS = { fer: 'F', cristal: 'C', 'éther': 'E', ether: 'E' };
    const AMOUNT = /^[\\d\\s\\u00a0\\u202f.,]+\\s*(?:k|M|G|Md)?$/;
    ls.forEach((e, i) => {
      const t = text(e);
      const m = t.match(/^([FCE]):\\s*(.+)$/);  // ancien affichage : « F: 899 »
      const letter = m ? m[1] : LABELS[t.toLowerCase()];  // affichage du 21/11 : « Fer » puis « 899 »
      const amount = m ? m[2] : (letter && i + 1 < ls.length && AMOUNT.test(text(ls[i + 1])) ? text(ls[i + 1]) : null);
      if (letter && amount !== null) { costs[letter] = amount; if (firstCost < 0) firstCost = i; }
    });
    let duration = '';
    for (let i = firstCost + 1; firstCost >= 0 && i < ls.length; i++) { if (DURATION.test(text(ls[i]))) { duration = text(ls[i]); break; } }
    const buttons = [...card.querySelectorAll('button')];
    const go = buttons.find((b) => /^__VERBE__\\b/i.test(buttonLabel(b)));
    const max = buttons.find((b) => /^(max|quantité maximale)/i.test(buttonLabel(b)));
    const reason = !go ? 'bouton de lancement absent' : !max ? 'bouton MAX absent' :
      max.disabled ? 'bouton MAX grisé' : 'bouton de lancement grisé';
    const quantity = card.querySelector('input[type=number]').value;
    return { name: text(h), owned, costs, duration, reason, quantity, can: !!go && !!max && __GO_OK__ && !max.disabled };
  });
  return { cards, queue };
}"""
)


def read_cards_js(verb: str, needs_enabled_go: bool = True) -> str:
    """Script de lecture des cartes dont le bouton de lancement commence par `verb` (« recruter », « lancer »…), en minuscules.
    `needs_enabled_go` faux : le bouton de lancement peut être grisé tant qu'aucune quantité n'est saisie (Appareils spécialisés,
    relevé sur le vrai jeu) ; seul MAX dit alors si l'on peut payer une unité."""
    return _READ_CARDS_JS.replace("__VERBE__", verb).replace("__GO_OK__", "!go.disabled" if needs_enabled_go else "true")


READ_POP_JS = read_cards_js("recruter")

# Marque la carte voulue (data-bot-target) pour que Playwright retrouve son champ et ses boutons ; false si elle est introuvable.
MARK_POP_JS = (
    "(args) => {"
    + _PRELUDE_JS
    + """
  const [wanted, attribute] = args;
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\\s+/g, ' ').trim();
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const [h, card] of popCards()) {
    if (norm(text(h)) !== wanted) continue;
    card.setAttribute(attribute, '1');
    return true;
  }
  return false;
}"""
)

CLEAR_MARK_JS = "(attribute) => document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute))"


async def clear_quantity(quantity) -> None:
    """Vide le champ de quantité quand rien n'est lancé : une valeur laissée fait afficher au jeu des coûts TOTAUX, que le passage
    suivant prendrait pour des coûts unitaires (et le jeu garde la valeur d'une planète à l'autre en Population)."""
    if await quantity.count() and await quantity.input_value():
        await quantity.fill("")


def parse_count(text: str | None) -> int | None:
    """« 20 150 » → 20150 ; None si illisible."""
    cleaned = re.sub(r"[\s  ]", "", str(text or ""))
    return int(cleaned) if re.fullmatch(r"\d+", cleaned) else None


def _display_step(value: float) -> float:
    """Plus petit écart visible sur un stock affiché par le jeu (« 30,243 M » → 1 000)."""
    if value >= 1e9:
        return 1e6
    if value >= 1e6:
        return 1e3
    return 1.0


@dataclass
class PopCard:
    name: str
    owned: int | None
    queued: int
    costs: dict[str, float]  # par unité à vide, total du lot après saisie
    unit_seconds: float | None  # durée d'UNE unité
    can: bool  # boutons MAX et « Recruter » présents et actifs
    unreadable: list[str] = field(default_factory=list)
    reason: str = "commande inactive"
    mode: str = ""
    quantity: int | None = None
    queue_busy: bool = False


def parse_card(raw: dict, queued: int) -> PopCard:
    unreadable: list[str] = []
    owned = parse_count(raw.get("owned"))
    if raw.get("owned") not in (None, "") and owned is None:
        unreadable.append(str(raw["owned"]))
    costs: dict[str, float] = {}
    for key, value in (raw.get("costs") or {}).items():
        try:
            costs[COST_KEYS[key]] = parse_amount(value)
        except ValueError:
            unreadable.append(f"{key}: {value}")
    return PopCard(raw["name"], owned, queued, costs, parse_duration(raw.get("duration") or ""), bool(raw.get("can")),
                   unreadable, raw.get("reason", "commande inactive"), raw.get("mode", ""), parse_count(raw.get("quantity")))


@dataclass
class Report:
    launched: list[str] = field(default_factory=list)
    idle: int = 0  # lignes sans rien à faire (objectif atteint, pas assez de ressources, en cours…)
    skipped: int = 0  # planètes non visitées : l'inventaire montre leurs effectifs déjà atteints


class PopulationPass(ConstructionPass):
    """Même accès à la page que les constructions (planète active, stocks, garde-fous), autre page du jeu."""

    def __init__(self, bot) -> None:
        super().__init__(bot)
        self._pops = {p.id: p for p in POPULATIONS}
        self._last_qty = 0  # quantité du dernier recrutement lancé
        self.batches: dict[str, tuple[str, int, float]] = {}

    # ------------------------------------------------------------------ lecture
    async def _read_pop_cards(self) -> dict[str, PopCard]:
        raw = await self._eval(READ_POP_JS)
        queue = {norm(name): count for name, count in raw["queue"].items()}
        cards = {norm(c["name"]): parse_card(c, queue.get(norm(c["name"]), 0)) for c in raw["cards"]}
        for card in cards.values():
            card.queue_busy = any(queue.values())
        return cards

    async def _cards_signature(self) -> tuple:
        """Effectifs et files affichés (comparés d'une lecture à l'autre pour savoir si la page est à jour)."""
        return tuple(sorted((name, card.owned, card.queued) for name, card in (await self._read_pop_cards()).items()))

    async def _open_staff(self) -> None:
        page = self.page
        if page.url.split("?")[0].rstrip("/").rsplit("/", 1)[-1] != "staff":
            await self._guard()
            root = page.url.split("/game/")[0] + "/game/" + page.url.split("/game/")[1].split("/")[0]
            await page.goto(f"{root}/staff", wait_until="domcontentloaded", timeout=30_000)
        for _ in range(40):
            if (await self._eval(READ_POP_JS))["cards"]:
                return
            await asyncio.sleep(0.25)
        raise GameUiError("la page « Population » ne s'affiche pas")

    async def _cards_of(self, tab: str, label: str) -> dict[str, PopCard]:
        """Cartes de l'onglet voulu ; clique sur l'onglet si la population cherchée n'est pas dans la vue affichée."""
        cards = await self._read_pop_cards()
        if norm(label) in cards:
            return cards
        button = self.page.get_by_role("tab", name=tab, exact=True)
        if not await button.count():
            raise GameUiError(f"onglet « {tab} » introuvable")
        await self._guard()
        await human.click(self.page, button.first, self.settings)
        end = time.monotonic() + TAB_SWITCH_SECONDS
        while time.monotonic() < end:
            cards = await self._read_pop_cards()
            if norm(label) in cards:
                break
            await asyncio.sleep(0.25)
        return cards

    # ------------------------------------------------------------------ un passage
    def _planets(self) -> list[str]:
        names = [p["name"] for p in self.bot.supervisor.scanned_planets]
        return names or self.bot.supervisor.prefs.get()["catalog"]["planets"]

    @staticmethod
    def _lines_for(planet: str, queue: list[dict]) -> list[dict]:
        """Lignes qui s'appliquent à cette planète, dans l'ordre de la liste, la première de chaque population seulement.
        La ligne la plus précise l'emporte, quel que soit l'ordre : celle d'une seule planète, puis celle de quelques planètes
        (anciennes lignes), puis celle de « toutes les planètes »."""
        applying = [ln for ln in queue if not ln["planets"] or planet in ln["planets"]]
        applying.sort(key=lambda ln: (not ln["planets"], len(ln["planets"])))  # tri stable : l'ordre de la liste départage le reste
        seen: set[str] = set()
        out = []
        for line in applying:
            if line["population"] not in seen:
                seen.add(line["population"])
                out.append(line)
        return sorted(out, key=queue.index)  # on traite les populations dans l'ordre de priorité de la liste

    @staticmethod
    def _at_target(planet: str, lines: list[dict], inventory: list[dict] | None) -> bool:
        """Vrai si l'inventaire montre que chaque ligne de cette planète est un effectif à atteindre déjà atteint (rien à y faire :
        inutile de la visiter). Sans relevé, ou avec une ligne d'un autre mode, on la visite comme avant."""
        known = next((p["units"] for p in inventory or [] if norm(p["name"]) == norm(planet)), None)
        return bool(known) and bool(lines) and all(
            ln["mode"] == "target" and known.get(ln["population"]) is not None and known[ln["population"]] >= ln["amount"] for ln in lines
        )

    async def run_pass(self) -> str:
        if optimisation_pass.automatic(self.bot, "populations"):
            return await optimisation_pass.run(self.bot, "populations")
        queue = self.bot.populations.get()["queue"]
        if not queue:
            return "aucune ligne de population réglée, rien à faire"
        planets = self._planets()
        if not planets:
            return "aucune planète connue : lancez un scan des planètes (Réglages › Compte et univers)"
        return await self._run_list(queue, planets)

    async def _run_list(self, queue: list[dict], planets: list[str]) -> str:
        report = Report()
        try:
            units = frozenset(line["population"] for line in queue if line["mode"] == "target")
            inventory = await self._refresh_inventory(units)
            for planet in planets:
                if optimisation_pass.list_paused(self.bot, "populations", planet):
                    continue
                now = time.monotonic()
                mine = self._lines_for(planet, queue)
                if self._at_target(planet, mine, inventory):  # objectifs déjà atteints d'après l'inventaire : la planète n'est pas visitée
                    for ln in mine:
                        self.bot.populations.mark_done(ln, planet)
                    report.skipped += 1
                    continue
                due = [
                    ln
                    for ln in mine
                    if self._cooldown.get((planet, ln["population"]), 0.0) <= now and not self.bot.populations.is_done(ln, planet)
                ]
                if not due:
                    continue
                await self._open_staff()
                await self._select_planet(planet)
                await self._settle(planet, self._cards_signature)
                for line in due:
                    outcome = await self._line(planet, line)
                    if outcome is None:
                        report.idle += 1
                    else:
                        report.launched.append(outcome)
                        if line["mode"] != "target":  # « une seule fois » : ne recommence plus sur cette planète (l'effectif à atteindre est géré dans _line)
                            self.bot.populations.mark_done(line, planet)
                await self._remember(planet, self._cards_signature)
        except Interrupted as exc:
            return self._report(report, f"interrompu ({exc})")
        except GameUiError as exc:
            self.bot.log(f"Population : {exc}.", "warn", event=True, kind="failure")
            return self._report(report, f"arrêté ({exc})")
        return self._finish_list(report, planets)

    def _finish_list(self, report: Report, planets: list[str]) -> str:
        dropped = self.bot.populations.drop_done(planets)
        for line in dropped:  # faites partout : la ligne disparaît de la liste
            what = self._pops[line["population"]].label
            self.bot.log(f"Population : ligne « {what} » terminée sur {where(line['planets'])}, retirée de la liste.", event=True, kind="launch")
        if dropped and not self.bot.populations.get()["queue"]:  # plus rien à faire : la fonctionnalité s'arrête d'elle-même
            self.bot.scheduler.update("populations", {"enabled": False})
            self.bot.log("Recrutement de population désactivé : toutes les lignes sont terminées.", event=True, kind="launch")
            return self._report(report, "liste terminée, fonctionnalité désactivée")
        return self._report(report, "")

    @staticmethod
    def _report(report: Report, stop: str) -> str:
        parts = [f"{len(report.launched)} recrutement(s) lancé(s)" + (" : " + ", ".join(report.launched) if report.launched else "")]
        parts.append(f"{report.idle} ligne(s) sans rien à faire")
        if report.skipped:
            parts.append(f"{report.skipped} planète(s) déjà à l'effectif")
        if stop:
            parts.append(stop)
        return " ; ".join(parts)

    @staticmethod
    def _wanted(line: dict, card: PopCard) -> int | None:
        """Quantité voulue ; None = tout ce que le jeu permet (MAX) ; 0 = rien à recruter."""
        if line["mode"] == "max":
            return None
        if line["mode"] == "fixed":
            return int(line["amount"])
        return max(0, int(line["amount"]) - (card.owned or 0) - card.queued)  # « target »

    async def _line(self, planet: str, line: dict) -> str | None:
        """Retourne « 4272 × Rempart de Fer sur Concorde » si un recrutement est lancé, sinon None."""
        pop = self._pops[line["population"]]
        card = (await self._cards_of(pop.tab, pop.label)).get(norm(pop.label))
        if card is None:
            self.bot.log(f"Population : « {pop.label} » est introuvable sur {planet}.", "warn", event=True, kind="failure")
            return None
        if line["mode"] == "target" and card.owned is None:
            self.bot.log(f"{pop.label} sur {planet} — effectif actuel illisible, cible non vérifiable.", event=True)
            return None
        wanted = self._wanted(line, card)
        if wanted == 0:
            self.bot.populations.mark_done(line, planet)  # effectif déjà atteint (les lignes « à chaque passage » ne sont jamais « faites »)
            return None
        if card.unreadable or not card.costs:
            self.bot.log(f"Population : « {pop.label} » sur {planet} : valeur illisible ({(card.unreadable or ['coût'])[0]}), rien recruté.", "warn", event=True, kind="failure")
            return None
        if not card.can and not card.queued:
            await self._blocked_card(planet, pop.label, card.costs, card.reason)
            return None
        if card.queued > 0:
            why = f"{card.queued} déjà en cours d'entraînement"
            self.bot.log(f"Population : « {pop.label} » sur {planet} : rien lancé ({why}).", event=True)
            return None
        sentence = await self._recruit(planet, pop, card, wanted, line.get("pilot"))
        if sentence is not None and line["mode"] == "target" and self._last_qty == wanted:
            self.bot.populations.mark_done(line, planet)  # tout ce qui manquait est lancé : l'effectif sera atteint
        return sentence

    # ------------------------------------------------------------------ recrutement
    async def _recruit(self, planet: str, pop, card: PopCard, wanted: int | None,
                       pilot: optimisation_pass.Payment | None = None) -> str | None:
        page = self.page
        await self._guard()
        if not await page.evaluate(MARK_POP_JS, [norm(pop.label), TARGET_ATTRIBUTE]):
            raise GameUiError(f"carte de {pop.label} introuvable")
        try:
            box = page.locator(f"[{TARGET_ATTRIBUTE}]").first
            quantity = box.locator("input[type=number]").first
            before, self._rates, self._before_at = await self._stocks_timed()
            await human.think(self.settings)
            await human.click(page, box.get_by_role("button", name=re.compile(r"^(MAX|Quantité maximale)", re.I)).first, self.settings)
            await asyncio.sleep(0.3)
            affordable = parse_count(await quantity.input_value())
            if affordable is None or affordable < 1:
                reason = "quantité MAX illisible" if affordable is None else "quantité MAX à zéro"
                await self._blocked_card(planet, pop.label, card.costs, reason)
                await clear_quantity(quantity)
                return None  # pas de quoi payer une seule unité
            qty = affordable if wanted is None else min(wanted, affordable)
            if qty != affordable:
                await human.click(page, quantity, self.settings)
                await quantity.fill(str(qty))
                await asyncio.sleep(0.3)
            if parse_count(await quantity.input_value()) != qty:
                await clear_quantity(quantity)
                raise GameUiError(f"la quantité saisie pour {pop.label} n'est pas celle demandée")
            go = box.get_by_role("button", name=re.compile(r"^Recruter\b", re.I)).first
            present = await go.count()
            if not present or not await go.is_enabled():
                why = "absent" if not present else "grisé"
                self.bot.log(f"{pop.label} sur {planet} — bouton de lancement {why} pour {qty} unité(s).", event=True)
                await clear_quantity(quantity)
                return None
            try:
                await self._verify_recruitment(pilot, planet, qty, card.costs)
            except (optimisation_pass.Deferred, Interrupted):
                await clear_quantity(quantity)
                raise
            await click_launch(page, go, self.settings, self.bot.log)  # file > 1 jour : le jeu demande de confirmer
        finally:
            await page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)
        wait = (card.unit_seconds or 1.0) * qty * COOLDOWN_MARGIN + COOLDOWN_EXTRA_SECONDS
        self._cooldown[(planet, pop.id)] = time.monotonic() + wait
        self._last_qty = qty
        sentence = f"{qty} × {pop.label} sur {planet}"
        self.batches[planet] = (pop.id, qty, time.time() + wait)
        await self._confirm(pop, card, qty, before, sentence, pilot.total if pilot else None)
        return sentence

    async def _verify_recruitment(self, pilot: optimisation_pass.Payment | None, planet: str, qty: int, unit: dict) -> None:
        await self._guard()
        if pilot:
            await pilot.verify(self, qty, unit)
        elif optimisation_pass.list_paused(self.bot, "populations", planet):
            raise Interrupted("priorités modifiées")

    async def _confirm(self, pop, card: PopCard, qty: int, before: dict, sentence: str,
                       total: dict | None = None) -> None:
        """Débit visible des ressources, ou effectif + file d'attente en hausse ; sinon le recrutement est « non confirmé »."""
        key = max(card.costs, key=lambda k: card.costs[k])
        expected = total[key] if total else card.costs[key] * qty
        was = before.get(key)
        visible = was is not None and expected >= 2 * _display_step(was)
        end = time.monotonic() + (builder.CONFIRM_SECONDS if visible else UNVERIFIABLE_WAIT_SECONDS)
        total_before = (card.owned or 0) + card.queued
        while time.monotonic() < end:
            now = (await self._stocks()).get(key) if visible else None
            if now is not None and builder.debit_seen(was, now, expected, self._rates.get(key, 0.0), time.monotonic() - self._before_at):
                self._confirmed(sentence)
                return
            seen = (await self._read_pop_cards()).get(norm(pop.label))
            if seen is not None and (seen.owned or 0) + seen.queued >= total_before + qty:
                self._confirmed(sentence)
                return
            await asyncio.sleep(0.3)
        if not visible:
            self.bot.log(f"Recrutement lancé : {sentence} (débit trop petit pour être vérifié à l'écran).", event=True, kind="launch")
            return
        self._unconfirmed += 1
        self.bot.log(f"Clic sur « Recruter » fait ({sentence}) mais le débit des ressources n'a pas été constaté ({self._stock_note(key, was, expected)}).", "warn", event=True, kind="attention")
        if self._unconfirmed >= UNCONFIRMED_LIMIT:
            optimisation_pass.suspend(self.bot, "populations")
            self.bot.log("Recrutement de population désactivé : deux lancements de suite non confirmés. Vérifiez à l'écran avant de le réactiver.", "error", event=True, kind="attention")
            raise Interrupted("désactivé après deux lancements non confirmés")

    def _confirmed(self, sentence: str) -> None:
        self._unconfirmed = 0
        self.bot.log(f"Recrutement lancé : {sentence}.", event=True, kind="launch")

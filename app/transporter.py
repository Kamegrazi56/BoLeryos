"""Transport de ressources vers une planète qui ne peut pas payer sa construction (Opérations › Transport).

Relevé sur le vrai jeu (2026-11-23, Asterion, lecture seule) :
  - `operations?method=PILLARS|FLEET&mission=TRANSPORT` : bloc 1 « Coordonnées » (champ « Cible » et liste « Vos colonies » :
    un bouton par planète, « <nom> <adresse> »), bloc 2 « Composition » (bouton « Modèles », champs « Quantité <unité> »),
    bloc 3 « Logistique et chargement » (« Capacité de soute », champs « Cargaison : Fer|Cristal|Éther ») ;
  - bouton de lancement `#raid-launch-btn` (Flotte, « LANCEMENT BLOQUÉ » tant qu'il est grisé) ou `#pillars-launch-btn`
    (Piliers, « VORTEX BLOQUÉ »). Par les Piliers l'envoi est instantané ; par la Flotte il prend une place de mission.
Par la Flotte comme par les Piliers, la composition se fait par quantités (voir transport_ships.py), jamais par modèle enregistré :
par les Piliers, ce sont les petits et grands transporteurs de la planète donneuse (lignes « Stock : N », vrai jeu 05/12).
Le bot ne touche jamais à « Mobilisation générale », « Réinitialiser » ni aux boutons de Piliers ou de champ de force.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from dataclasses import replace
import math
import random
import re
import time

from playwright.async_api import Error as PlaywrightError

from . import human
from .builder import UNCONFIRMED_LIMIT, debit_seen, parse_duration
from .excavator import wait_enabled
from .explorations import METHODS
from .explorer import CLEAR_MARK_JS, LAUNCH_STATE_JS, MARK_TARGET_JS, TARGET_ATTRIBUTE, TARGET_VALUE_JS, ExplorationPass
from .numbers import norm, parse_amount
from .optimisation_pass import list_paused, reserved
from .fleet_funding import Offer, plan
from .funding_diagnostics import quantities, refusal
from .planets import GameUiError, Interrupted
from .slots import MISSIONS_COUNT_JS, allowance
from .transport_ships import FRET_JS, HOLD_JS, SHIP_ROWS_JS, fit_cargo, parse_available, parse_frets, parse_volume, pick_ships, transporters
from .transport_trips import Trips
from .transports import RESOURCES, with_margin

# Kael affiche une icône à côté du compteur. Un même bloc peut contenir
# plusieurs éléments. Ne jamais chercher une fraction ailleurs sur la page.
TRANSPORT_COUNT_JS = r"""() => {
  const pattern = /^missions\s*actives\s*:?\s*(\d+)\s*\/\s*(\d+)$/i;
  const counts = new Map();
  for (const el of document.querySelectorAll('body *')) {
    if (!(el instanceof HTMLElement) || !/missions/i.test(el.textContent)) continue;
    if (!el.getClientRects().length || getComputedStyle(el).visibility !== 'visible') continue;
    const match = pattern.exec(el.innerText.trim());
    if (!match) continue;
    const active = Number(match[1]), max = Number(match[2]);
    if (!Number.isSafeInteger(max) || max < 1 || active > max) return null;
    counts.set(active + '/' + max, [active, max]);
  }
  return counts.size === 1 ? counts.values().next().value : null;
}"""
COUNTER_WAIT_SECONDS = 5.0
PAGE_WAIT_SECONDS = 10.0
LAUNCH_WAIT_SECONDS = 4.0
TRANSIT_FALLBACK_SECONDS = 1800.0  # temps de vol illisible : on attend 30 minutes avant de renvoyer vers la même planète
HUMAN_EXTRA_SECONDS = (30.0, 300.0)  # délai variable ajouté au temps de vol (comportement humain : 30 s à 5 min)
RETRY_COOLDOWN_SECONDS = 600.0  # après un envoi par les Piliers qui n'a pas suffi : pas de nouvel essai tout de suite
LAUNCH_IDS = {"PILLARS": "#pillars-launch-btn", "FLEET": "#raid-launch-btn"}
BLOCK_GAP_SECONDS = 0.3
TARGET_CHECK_SECONDS = 0.8  # le jeu calcule l'avertissement de capacité juste après la saisie de la cargaison
MAX_HALVINGS = 6  # cargaison réduite de moitié au plus 6 fois (jusqu'à 1/64) quand l'entrepôt de la cible est trop plein
TARGET_FULL_WHY = "la planète cible ne peut pas accueillir ces ressources (entrepôt plein)"
# Vrai jeu (capture du 28/11, Aurore-Bis) : encadré rouge « La planète cible ne peut pas accueillir autant de ressources. »
# au-dessus du bouton de lancement, qui reste cliquable : c'est donc à nous de lire l'avertissement avant de cliquer.
TARGET_FULL_JS = """() => [...document.querySelectorAll('main *')].some(
  (e) => e.children.length === 0 && e.getClientRects().length > 0 && /ne peut pas accueillir/i.test(e.textContent || ''))"""
SENT_NOTE = "arrivée immédiate"
# Valeur qui suit « Temps de trajet » sur la page (relevé du vrai jeu : « — » tant que la mission n'est pas valide).
TRAVEL_TIME_JS = """() => {
  const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
  const leaves = [...document.querySelectorAll('main *')].filter((e) => e.children.length === 0 && e.getClientRects().length > 0 && text(e));
  const i = leaves.findIndex((e) => /^Temps de trajet$/i.test(text(e)));
  return i >= 0 && leaves[i + 1] ? text(leaves[i + 1]) : null;
}"""
_CLOCK_RE = re.compile(r"^(?:(\d+)\s*[jd]\s*)?(\d{1,3}):(\d{2}):(\d{2})$", re.IGNORECASE)


def parse_travel(text: str | None) -> float | None:
    """« 00:37:14 » → 2234.0 ; « 1j 02:03:04 » ou « 37m 14s » acceptés. None si illisible ou nul (« — »)."""
    raw = (text or "").strip()
    match = _CLOCK_RE.match(raw)
    if match:
        days, hours, minutes, seconds = (int(v or 0) for v in match.groups())
        total = days * 86400.0 + hours * 3600.0 + minutes * 60.0 + seconds
    else:
        total = parse_duration(raw) or 0.0
    return total if total > 0 else None


def transit_wait(travel: float | None) -> float:
    """Attente avant un nouvel envoi vers la même planète : temps de vol + 30 s à 5 min au hasard."""
    return (travel if travel else TRANSIT_FALLBACK_SECONDS) + random.uniform(*HUMAN_EXTRA_SECONDS)


def _closed_piliers(bot, planet: str) -> bool:
    """Les Piliers de la planète sont-ils fermés ? (état lu dans « Gérer les Piliers » ; inconnu : on essaie quand même)."""
    info = (bot.pillars.status().get("planets") or {}).get(planet) or {}
    return info.get("closed") is True


def _amounts(remaining: dict[str, int], stocks: dict[str, float | None]) -> dict[str, int]:
    """Ce que la donneuse peut envoyer : le besoin restant, plafonné par son stock du moment."""
    out: dict[str, int] = {}
    for name in RESOURCES:
        have = stocks.get(name)
        if remaining.get(name, 0) > 0 and have is not None and have >= 1:
            out[name] = min(remaining[name], math.floor(have))
    return out


class TransportPass(ExplorationPass):
    """Envoi des ressources qui manquent à une planète, depuis les planètes donneuses."""

    feature_id = "constructions"  # places de mission : comme les constructions, sans priorité particulière

    def __init__(self, bot, trips: Trips | None = None) -> None:
        super().__init__(bot, bot.explorations)
        self.counter_errors: set[str] = set()
        self.trips = trips or Trips(bot._settings.data_dir)
        self.bookings = self.trips.bookings
        self._lines: dict[str, list[dict]] = {}
        self._offers: dict[str, Offer | None] = {}
        self._excluded: dict[str, str] = {}
        self._debit_note = ""
        self._gave: set[str] = set()
        self._until: dict[str, float] = {}  # planète destinataire → heure avant laquelle on n'envoie plus rien
        self._arrivals = self.trips.arrivals  # planète destinataire → heure (epoch) d'arrivée du dernier envoi spatial
        self._travel: float | None = None  # temps de vol lu avant le dernier lancement spatial
        self._purpose = ""  # bâtiment que l'envoi en cours doit payer : écrit au journal avec le transport

    def cooling(self, planet: str) -> bool:
        return self._until.get(planet, 0.0) > time.monotonic() or self.arrival(planet) is not None

    def arrival(self, planet: str) -> float | None:
        """Heure (epoch) d'arrivée d'un transport spatial en route vers `planet` ; None s'il n'y en a pas (ou s'il est arrivé)."""
        at = self._arrivals.get(planet)
        return at if at is not None and at > time.time() else None

    def hold(self, planet: str, seconds: float) -> None:
        self._until[planet] = max(self._until.get(planet, 0.0), time.monotonic() + seconds)

    # ------------------------------------------------------------------ envoi
    def begin(self, lines: dict[str, list[dict]], fresh: list[dict] | None = None) -> None:
        """Les offres ne valent que pour un passage. Les réservations suivent le niveau financé."""
        self.counter_errors.clear()
        # Une ligne déjà satisfaite ne doit pas bloquer un don si sa fiche est absente.
        levels = {norm(row["name"]): row["levels"] for row in fresh or []}
        self._lines = {
            name: [line for line in rows if levels.get(norm(name), {}).get(line["building"], -1) < line["level"]]
            for name, rows in lines.items()
        }
        self._offers.clear()
        self._excluded.clear()
        self._gave.clear()
        for name, (building, level) in list(self.bookings.items()):
            if not self.arrival(name) and not any(row["building"] == building and row["level"] >= level for row in lines.get(name, [])):
                self.release(name)

    def forget_offer(self, name: str) -> None:
        """Après une dépense, relire les stocks et la file avant tout don."""
        self._offers.pop(name, None)

    def release(self, name: str) -> None:
        if name in self.bookings:
            try:
                self.trips.release(name)
            except OSError:
                self.bot.log("Transport : suppression du compteur de voyages impossible.", "warn", event=True)
            self._until.pop(name, None)
            if (self.bot.builder._states.get(name) or {}).get("wait"):
                self.bot.builder._states.pop(name)

    async def _local_offer(self, name: str) -> Offer | None:
        """Lire les objectifs même si la donneuse vient après la destination dans la liste."""
        lines = self._lines.get(name, [])
        end, cards = await self._construction_cards(name, lines)
        raw = await self._stocks()
        if any(raw.get(key) is None for key in RESOURCES):
            self._excluded[name] = "stock illisible " + ", ".join(k for k in RESOURCES if raw.get(k) is None)
            return None
        stocks = Counter({key: math.floor(raw[key]) for key in RESOURCES})
        # Le chantier actif est déjà payé. Seule une file constatée sur le jeu
        # dispense de réserver le prochain niveau, jamais un simple délai mémorisé.
        if (end and end > time.time()) or any(card.busy for _, card in cards.values()):
            return Offer(stocks, Counter(), 0)
        first = None
        for line in lines:
            _, card = cards.get(norm(self._labels[line["building"]]), (None, None))
            label = self._labels[line["building"]]
            if not card or card.level is None:
                self._excluded[name] = f"{label} introuvable" if not card else f"niveau de {label} illisible"
                return None
            if card.level >= line["level"]:
                continue
            if not card.costs or None in card.costs.values():
                self._excluded[name] = f"coût de {label} illisible"
                return None
            cost = Counter({k: math.ceil(v) for k, v in card.costs.items()})
            if not cost - stocks:
                return Offer(stocks, cost, 0)
            if first is None:
                first = cost
        return Offer(stocks, first or Counter(), 0, flexible=bool(first))

    async def _fleet_offers(self, target: str, settings: dict, missing: dict) -> dict[str, Offer]:
        offers = {}
        for name in settings["donors"]:
            if name == target:
                continue
            remaining = self.trips.remaining(target, name, settings["max_trips"])
            if not remaining:
                self._excluded[name] = "maximum de voyages atteint pour ce chantier"
                continue
            if self.trips.returning(target, name):
                self._excluded[name] = "retour des transporteurs attendu"
                continue
            if name in self.bookings or reserved(self.bot, name):
                self._excluded[name] = "réservée pour un chantier"
                continue
            state = self.bot.builder._states.get(name, {})
            if (state.get("wait") or 0) > time.time():
                self._excluded[name] = "transport en route"
                continue
            if name not in self._offers:
                self._offers[name] = None
                try:
                    offer = await self._local_offer(name)
                    self._offers[name] = offer
                except GameUiError as exc:
                    self._excluded[name] = str(exc)
                    self.bot.log(f"Transport : {name} écartée ({exc}).", "warn", event=True)
            offer = self._offers[name]
            if not offer:
                continue
            if not (offer.available(True) & Counter(missing)):
                held = offer.stocks - offer.available(True)
                self._excluded[name] = f"aucun surplus utile (stock {quantities(offer.stocks)}, réservé {quantities(held)})"
                continue
            if not offer.capacity:
                try:
                    offer.capacity = await self._fleet_capacity(name, settings["ships"])
                except GameUiError as exc:
                    self._excluded[name] = str(exc)
                    self.bot.log(f"Transport : {name} écartée ({exc}).", "warn", event=True)
            if offer.capacity:
                offers[name] = replace(offer, trips=remaining)
        return offers

    async def _fleet_capacity(self, name: str, ships: list[str]) -> int:
        await self._open_transport("FLEET")
        await self._select_planet(name)
        await self._settle(name)
        available = parse_available(await self.page.evaluate(SHIP_ROWS_JS))
        capacity = 0
        for ship in ships:
            if available.get(ship):
                hold = self.bot.transport_ships.hold_of(ship) or await self._measure(ship)
                capacity += available[ship] * (hold or 0)
        if not capacity:
            seen = {k: available.get(k, 0) for k in ships}
            self._excluded[name] = (f"soute illisible ({quantities(seen)})" if any(seen.values())
                                    else "aucun vaisseau disponible relevé parmi " + ", ".join(ships))
        return capacity

    async def supply(self, target: str, missing: dict[str, float], purpose: str = "",
                     *, objective: tuple[str, int]) -> dict:
        self._purpose = purpose
        s = self.bot.transports.get()
        out = {"sent": {}, "instant": False, "note": "", "details": {"target": target, "purpose": purpose, "state": "blocked"}}
        coords = self._coords(target)
        if not coords or target in self._gave or self.cooling(target):
            out["note"] = "adresse inconnue" if not coords else (
                "planète déjà donneuse pendant ce passage" if target in self._gave else "délai entre envois en cours")
            return out
        reasons = []
        try:
            if s["method"] == "PILLARS":
                await self._pillars(target, coords, missing, s, out, reasons)
            rest = Counter(missing) - Counter(out["sent"])
            if rest and not s["ships"]:
                reasons.append(f"reste {quantities(rest)}, aucun vaisseau configuré en secours")
            if rest and s["ships"]:
                await self._fleet(target, coords, rest, objective, s, out, reasons)
        except GameUiError as exc:
            reasons.append(str(exc))
            self.bot.log(f"Transport : {exc}.", "warn", event=True, kind="failure")
        out["note"] = " ; ".join(reasons)
        left = Counter(missing) - Counter(out["sent"])
        if left and out["sent"]:
            why = out["note"] or ("nouveau calcul après le retour des transporteurs"
                                  if s["max_trips"] > 1 else "cause non déterminée")
            self.bot.log(f"Transport partiel vers {target} — reste {quantities(left)} pour {purpose}. {why}", event=True,
                         transport={**out["details"], "state": "partial", "remaining": dict(left)})
        if self.arrival(target):
            out["instant"] = False
        if not out["sent"] and not self.cooling(target):
            self.hold(target, RETRY_COOLDOWN_SECONDS)
        return out

    async def _pillars(self, target: str, coords: str, missing: dict, s: dict, out: dict, reasons: list) -> None:
        remaining = Counter(with_margin(missing, s["margin"]))
        for name in s["donors"]:
            if not remaining:
                break
            if name == target or name in self.bookings or reserved(self.bot, name):
                reasons.append(f"{name} — " + ("planète destinataire" if name == target else "réservée pour un chantier"))
                continue
            if _closed_piliers(self.bot, name):
                reasons.append(f"{name} : Piliers fermés")
                continue
            sent, why = await self._send(name, target, coords, remaining, "PILLARS", [])
            if sent:
                self._offers.pop(name, None)
                out["instant"] = True
                out["sent"] = dict(Counter(out["sent"]) + Counter(sent))
                remaining -= Counter(sent)
            else:
                if why == "envoi non confirmé":
                    out["details"]["state"] = "uncertain"
                reasons.append(f"{name} : {why}")

    async def _fleet(self, target: str, coords: str, missing: dict, objective: tuple[str, int],
                     s: dict, out: dict, reasons: list) -> None:
        offers = await self._fleet_offers(target, s, missing)
        details = out["details"]
        details["excluded"] = {n: self._excluded[n] for n in s["donors"]
                               if n != target and n not in offers and n in self._excluded}
        excluded = [f"{n} — {reason}" for n, reason in details["excluded"].items()]
        if not offers:
            reasons.append("aucune donneuse disponible")
            reasons.extend(excluded or ["aucune autre planète donneuse configurée"])
            return
        await self._open_transport("FLEET")
        slots, why = await self._room(target)
        free: dict[str, Counter] = {}
        orders = plan(offers, missing, s["margin"], slots, available=free)
        if not orders:
            details["maximum"] = self.bot.slots.seen().get("max")
            reasons.append(refusal(offers, free, missing, slots, details=details))
            reasons.extend(excluded)
            if why:
                reasons.append(why)
            return
        for name, cargo in orders.items():
            sent, why = await self._send(name, target, coords, cargo, "FLEET", s["ships"], objective, s)
            if not sent:
                if why == "envoi non confirmé":
                    details["state"] = "uncertain"
                why = f"{name} — {why}"
                reasons.append(why)
                if target in self.bookings:
                    self.bot.log(f"Transport vers {target} : {why}. Réserve conservée.", "warn", event=True, kind="failure")
                break
            out["instant"] = False
            out["sent"] = dict(Counter(out["sent"]) + Counter(sent))

    def _reserve_flight(self, donor: str, target: str, objective: tuple[str, int]) -> None:
        """Un clic au résultat incertain doit lui aussi empêcher une double expédition."""
        self._gave.add(donor)
        self._offers.pop(donor, None)
        wait = transit_wait(self._travel)
        self.hold(target, wait)
        self.trips.reserve(target, donor, objective, wait, self._travel or TRANSIT_FALLBACK_SECONDS)
        self._log_transit(target, self._arrivals[target] - time.time())

    def _still_requested(self, name: str, objective: tuple[str, int]) -> bool:
        settings = self.bot.constructions.get()
        rows = self._lines_for(name, settings["queue"], self._targets(settings))
        return any(row["building"] == objective[0] and row["level"] >= objective[1] for row in rows)

    def _log_transit(self, target: str, wait: float) -> None:
        known = "temps de vol lu" if self._travel else "temps de vol illisible, 30 min comptées"
        self.bot.log(f"Transport spatial vers {target} : prochain envoi dans {round(wait / 60)} min ({known}, plus un délai aléatoire).", event=True)

    @staticmethod
    def _stock_refusal(remaining: dict, stocks: dict, wanted: dict) -> str:
        unknown = [k for k in remaining if stocks.get(k) is None]
        if unknown:
            return "stock illisible — " + ", ".join(unknown)
        return f"stock insuffisant pour le plan, prévu {quantities(remaining)}, mobilisable {quantities(wanted)}"

    async def _check_departure(self, donor: str, target: str, objective: tuple[str, int] | None,
                               settings: dict | None) -> str:
        room, why = await self._room(target)
        if room <= 0:
            return f"plus de place de mission ({why})"
        if not objective or self.bot.transports.get() != settings or not self._still_requested(target, objective):
            return "réglages modifiés"
        if norm(await self._current_planet()) != norm(donor):
            return "la planète active a changé"
        if not self.trips.remaining(target, donor, settings["max_trips"]) or self.trips.returning(target, donor):
            return "voyage supplémentaire indisponible"
        if list_paused(self.bot, "constructions", target) or reserved(self.bot, donor):
            return "pilotage ou priorités modifiés avant le départ"
        self._reserve_flight(donor, target, objective)
        return ""

    async def _send(self, donor: str, target: str, coords: str, remaining: dict[str, int], method: str,
                    choice: list[str], objective: tuple[str, int] | None = None,
                    settings: dict | None = None) -> tuple[dict[str, int], str]:
        """Prépare et lance un envoi depuis `donor`. `choice` : vaisseaux cochés (Flotte) ; vide par les Piliers.
        Retourne (quantités envoyées, raison de l'échec)."""
        page = self.page
        frets = await self._pillar_frets() if method == "PILLARS" else {}
        await self._open_transport(method)
        await self._select_planet(donor)
        await self._settle(donor)
        stocks = await self._stocks()
        wanted = _amounts(remaining, stocks)
        if not wanted or (method == "FLEET" and wanted != remaining):
            return {}, self._stock_refusal(remaining, stocks, wanted)
        if not await self._pick_target(target, coords):
            return {}, f"destination {target} refusée par le jeu"
        go = page.locator(LAUNCH_IDS[method])
        wanted, why = await self._compose(donor, method, choice, wanted, go, frets)
        if not wanted:
            return {}, why
        sent = await self._cargo_values(wanted)
        if method == "FLEET" and sent != remaining:
            return {}, f"cargaison prévue {quantities(remaining)}, saisie relue {quantities(sent)}"
        self._travel = parse_travel(await page.evaluate(TRAVEL_TIME_JS)) if method == "FLEET" else None
        before, rates, at = await self._stocks_timed()
        if method == "FLEET":
            offer = self._offers[donor]
            current = Counter({k: v for k, v in before.items() if v is not None})
            reserve = Counter() if offer.flexible and offer.reserve - current else offer.reserve
            if any((before.get(k) or 0) < q + reserve[k] for k, q in sent.items()):
                return {}, f"stock lu {quantities(before)}, envoi {quantities(sent)}, réserve requise {quantities(reserve)}"
        await self._guard()
        await human.think(self.settings)
        if method == "FLEET":
            why = await self._check_departure(donor, target, objective, settings)
            if why:
                return {}, why
        elif list_paused(self.bot, "constructions", target) or reserved(self.bot, donor):
            raise Interrupted("pilotage ou priorités modifiés avant le départ")
        await human.click(page, go.first, self.settings)
        sentence = ", ".join(f"{qty} {name}" for name, qty in sent.items()) + f" de {donor} vers {target} ({METHODS[method]})"
        if self._purpose:
            sentence += f", pour {self._purpose}"
        context = {"target": target, "purpose": self._purpose, "origin": donor, "method": method}
        if method == "FLEET" and settings["max_trips"] > 1:
            sentence += f" (voyage {self.trips.counts[target][donor]}/{settings['max_trips']} depuis {donor})"
        return await self._confirm_send(before, rates, at, sent, sentence, context)

    async def _confirm_send(self, before: dict, rates: dict, at: float, sent: dict[str, int], sentence: str,
                            context: dict | None = None) -> tuple[dict[str, int], str]:
        self._debit_note = "mesure indisponible"
        if await self._stock_debited(before, rates, at, sent):
            self._unconfirmed = 0
            self.bot.log(f"Transport lancé : {sentence}.", event=True, kind="launch",
                         transport={**context, "state": "sent", "cargo": sent} if context else None)
            return sent, ""
        self._unconfirmed += 1
        self.bot.log(f"Clic de lancement fait ({sentence}) mais le débit des ressources n'a pas été constaté ({self._debit_note}). Départ incertain.",
                     "warn", event=True, kind="attention", transport={**context, "state": "uncertain"} if context else None)
        if self._unconfirmed >= UNCONFIRMED_LIMIT:
            self._stop_sending()
            self.bot.log("Transport désactivé : deux envois de suite non confirmés. Vérifiez à l'écran avant de le réactiver.", "error", event=True, kind="attention")
            raise Interrupted("transport désactivé après deux envois non confirmés")
        return {}, "envoi non confirmé"

    def _stop_sending(self) -> None:
        self.bot.transports.replace({**self.bot.transports.get(), "enabled": False})

    async def _compose(self, donor: str, method: str, choice: list[str], wanted: dict[str, int],
                       go, frets: dict[str, int]) -> tuple[dict[str, int], str]:
        """Compose l'envoi et remplit la cargaison jusqu'à ce que le lancement soit possible.
        Retourne (cargaison prête, raison d'échec) ; cargaison vide = échec."""
        if method == "FLEET":
            return await self._compose_ships(donor, choice, wanted, go)
        return await self._compose_pillars(wanted, go, frets)

    async def _ready(self, wanted: dict[str, int], go) -> tuple[dict[str, int], str]:
        """Attend que le lancement soit possible, sans l'avertissement « la planète cible ne peut pas accueillir autant de
        ressources » (le bouton reste actif : on le lit nous-mêmes). Avertissement : cargaison réduite de moitié, jusqu'à
        MAX_HALVINGS fois. Retourne (cargaison prête, raison) ; ({}, "") = lancement grisé pour une autre raison."""
        for _ in range(MAX_HALVINGS + 1):
            await asyncio.sleep(TARGET_CHECK_SECONDS)
            if await self.page.evaluate(TARGET_FULL_JS):
                wanted = {k: v // 2 for k, v in wanted.items() if v // 2 > 0}
                if not wanted:
                    break
                self.bot.log("Transport : la planète cible ne peut pas accueillir autant de ressources, cargaison réduite de moitié.", event=True)
                await self._fill_cargo(wanted)
                continue
            return (wanted, "") if await wait_enabled(go, LAUNCH_WAIT_SECONDS) else ({}, "")
        return {}, TARGET_FULL_WHY

    async def _blocked_reason(self) -> str:
        state = await self.page.evaluate(LAUNCH_STATE_JS)
        shown = " ; ".join(state["buttons"] + state["facts"]) or "rien de lisible"
        return f"lancement impossible avec la composition choisie ; la page affiche : {shown}"

    async def _ship_hold(self, name: str) -> int:
        return self.bot.transport_ships.hold_of(name) or await self._measure(name) or 0

    async def _compose_ships(self, donor: str, chosen: list[str], wanted: dict[str, int], go) -> tuple[dict[str, int], str]:
        """Voie Flotte : le nombre de vaisseaux est calculé pour porter la cargaison (soute lue sur le jeu), dans la limite de
        ceux qui sont disponibles sur la planète à cet instant ; si la soute ne suffit pas, la cargaison est réduite d'autant."""
        page = self.page
        available = parse_available(await page.evaluate(SHIP_ROWS_JS))
        hold: dict[str, int] = {}
        for name in chosen:
            if available.get(name, 0) > 0:
                hold[name] = await self._ship_hold(name)
        counts, room = pick_ships(chosen, available, hold, sum(wanted.values()))
        if not counts:
            if hold:
                return {}, f"soute inutilisable pour {quantities(wanted)} (capacités {quantities(hold)})"
            return {}, "aucun vaisseau disponible relevé parmi " + ", ".join(chosen)
        return await self._load(counts, room, wanted, go)

    async def _load(self, counts: dict[str, int], room: int, wanted: dict[str, int], go) -> tuple[dict[str, int], str]:
        """Saisit les quantités de vaisseaux puis la cargaison (réduite à la place obtenue), et attend le lancement possible."""
        for name, count in counts.items():
            await self._set_quantity(name, count)
        wanted = fit_cargo(wanted, room)
        await self._fill_cargo(wanted)
        ready, why = await self._ready(wanted, go)
        return (ready, "") if ready else ({}, why or await self._blocked_reason())

    async def _compose_pillars(self, wanted: dict[str, int], go, frets: dict[str, int]) -> tuple[dict[str, int], str]:
        """Voie Piliers (GRAZI-152) : aucun modèle, la planète donneuse n'a besoin que de petits ou grands transporteurs.
        Le nombre d'unités est calculé pour porter la cargaison, dans la limite du stock affiché. Soute d'une unité : celle
        lue sur la page de Piliers quand elle bouge avec la saisie, sinon le « FRET » de la page Appareils spécialisés (GRAZI-189)."""
        available = parse_available(await self.page.evaluate(SHIP_ROWS_JS))
        names = transporters(available)
        if not names:
            return {}, "aucun petit ni grand transporteur sur la planète donneuse"
        hold = {name: await self._pillar_hold(name, available, names) or frets.get(name) or 0 for name in names}
        counts, room = pick_ships(names, available, hold, sum(wanted.values()))
        if not counts:
            return {}, await self._unreadable_hold_reason(names, available, frets)
        return await self._load(counts, room, wanted, go)

    async def _unreadable_hold_reason(self, names: list[str], available: dict[str, int], frets: dict[str, int]) -> str:
        """Raison d'échec avec ce que les pages affichaient vraiment : sans cela, un journal ne dit pas pourquoi la soute est illisible."""
        seen = await self.page.evaluate(HOLD_JS)
        stock = ", ".join(f"{n} : {available.get(n, 0)}" for n in names)
        fret = ", ".join(f"{n} : {v}" for n, v in frets.items()) or "aucun lu"
        return (f"soute des transporteurs illisible sur la page des Piliers (stock {stock} ; capacité « {seen['capacity']} », "
                f"espace libre « {seen['free']} » ; fret lu sur Appareils spécialisés : {fret})")

    async def _pillar_frets(self) -> dict[str, int]:
        """Soute d'UNE unité de chaque appareil, lue sur Appareils spécialisés (champ « FRET » de la carte). Lecture seule ;
        jamais d'exception : une page qui ne répond pas donne {} et on retombe sur la lecture de la page des Piliers.
        Aucune planète n'est choisie ici : le FRET est le même pour toutes, et sur le vrai jeu (Kael, 06/12) le sélecteur de
        planète n'existe pas encore juste après l'ouverture de la page (« sélecteur de planète introuvable »)."""
        try:
            return await self.read_device_frets()
        except (GameUiError, PlaywrightError) as exc:
            self.bot.log(f"Transport : soute lue sur Appareils spécialisés impossible ({exc}).", "warn", event=True)
        return {}

    async def read_device_frets(self, names: tuple[str, ...] = ()) -> dict[str, int]:
        """Attendre la carte demandée même si d’autres appareils apparaissent avant elle."""
        await self._goto("specialized")
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end:
            found = parse_frets(await self.page.evaluate(FRET_JS))
            if found and (not names or any(name in found for name in names)):
                return found
            await asyncio.sleep(0.5)
        return {}

    async def _pillar_hold(self, name: str, available: dict[str, int], names: list[str]) -> int | None:
        """Soute utilisable d'UNE unité. La page lit « Capacité de soute » ; si elle ne bouge pas quand on saisit 1 (cas du vrai
        jeu le 05/12 : capacité de tout le stock, 139 000 m³ par Grand Transporteur), elle est divisée par le stock quand un seul
        type de transporteur existe. Sinon inconnue ici : `_compose_pillars` se rabat sur le « FRET » de la page Appareils
        spécialisés, à défaut le type est sauté plutôt que deviné."""
        before = await self.page.evaluate(HOLD_JS)
        cargo, free = await self._measure_ship(name)
        if cargo != parse_volume(before["capacity"]):
            return free or cargo
        total = parse_volume(before["free"]) or parse_volume(before["capacity"])
        stock = available.get(name, 0)
        return total // stock if total and stock and names == [name] else None

    async def _set_quantity(self, name: str, count: int) -> None:
        field = self.page.get_by_label(f"Quantité {name}", exact=True).filter(visible=True)
        if not await field.count():
            raise GameUiError(f"champ « Quantité {name} » introuvable")
        await self._guard()
        await human.click(self.page, field.first, self.settings)
        await field.first.fill(str(count) if count else "")

    async def _measure_ship(self, name: str) -> tuple[int | None, int | None]:
        """(capacité de soute, espace libre) d'UN vaisseau : on en met un dans la composition, on lit la page, on le retire."""
        await self._set_quantity(name, 1)
        try:
            end = time.monotonic() + LAUNCH_WAIT_SECONDS
            while time.monotonic() < end:
                hold = await self.page.evaluate(HOLD_JS)
                cargo, free = parse_volume(hold["capacity"]), parse_volume(hold["free"])
                if cargo:
                    return cargo, free
                await asyncio.sleep(0.25)
            return None, None
        finally:
            await self._set_quantity(name, 0)

    async def _measure(self, name: str) -> int | None:
        cargo, free = await self._measure_ship(name)
        return free or cargo

    # ------------------------------------------------------------------ relevé des vaisseaux des planètes donneuses
    async def scan_ships(self, planets: list[str], source: str) -> dict:
        """Relève, planète par planète, les vaisseaux disponibles et la soute d'un vaisseau (lecture seule : rien n'est lancé).
        Ne lève jamais : renvoie {"error": raison} (vide si tout s'est bien passé)."""
        if self.scanning:
            return {"error": "relevé déjà en cours"}
        if not planets:
            return {"error": "Choisissez d'abord au moins une planète donneuse."}
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            return {"error": reason[0].upper() + reason[1:]}
        self.scanning = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                await self.bot.claim_bonus()
                problems = await self._scan_each(planets)
            self.bot.log(f"Transport : vaisseaux relevés ({source}) sur {len(planets) - len(problems)} planète(s)"
                         + (f" — {' ; '.join(problems)}" if problems else "") + ".", "warn" if problems else "info", event=True)
            return {"error": " ; ".join(problems)}
        except (Interrupted, GameUiError) as exc:
            self.bot.log(f"Transport : relevé des vaisseaux impossible ({exc}).", "warn", event=True)
            return {"error": f"Relevé impossible : {exc}"}
        finally:
            self.scanning = False

    async def _scan_each(self, planets: list[str]) -> list[str]:
        problems: list[str] = []
        for planet in planets:
            try:
                self.bot.transport_ships.set_planet(planet, await self._read_ships(planet))
            except GameUiError as exc:
                problems.append(f"{planet} : {exc}")  # l'ancien relevé de cette planète est gardé
        return problems

    async def _read_ships(self, planet: str) -> list[dict]:
        await self._open_transport("FLEET")
        await self._select_planet(planet)
        await self._settle(planet)
        available = parse_available(await self.page.evaluate(SHIP_ROWS_JS))
        ships = []
        for name, count in available.items():
            cargo, free = await self._measure_ship(name) if count > 0 else (None, None)  # sans vaisseau, le jeu ne laisse rien saisir
            ships.append({"name": name, "available": count, "cargo": cargo, "free": free})
        return ships

    # ------------------------------------------------------------------ page Opérations › Transport
    async def _open_transport(self, method: str) -> None:
        await self._goto(f"operations?method={method}&mission=TRANSPORT")
        end = time.monotonic() + PAGE_WAIT_SECONDS
        while time.monotonic() < end:
            if await self.page.evaluate(MARK_TARGET_JS, TARGET_ATTRIBUTE):
                await self.page.evaluate(CLEAR_MARK_JS, TARGET_ATTRIBUTE)
                if await self.page.get_by_label("Cargaison : Fer", exact=True).count():
                    return
            await asyncio.sleep(0.25)
        raise GameUiError(f"la page Opérations › {METHODS[method]} › Transport ne s'affiche pas")

    async def _transport_count(self, target: str) -> list[int]:
        """Attendre le compteur après l'ouverture du formulaire, sans reprendre une ancienne valeur."""
        deadline = time.monotonic() + COUNTER_WAIT_SECONDS
        previous = None
        readings: set[tuple[int, int]] = set()
        while time.monotonic() < deadline:
            await self._guard()
            count = await self.page.evaluate(TRANSPORT_COUNT_JS)
            if count and count == previous:
                return count
            if count:
                readings.add(tuple(count))
            previous = count
            await asyncio.sleep(0.25)
        self.counter_errors.add(target)
        detail = "aucune valeur exploitable" if not readings else "lectures non stabilisées " + ", ".join(
            f"{active}/{limit}" for active, limit in sorted(readings))
        raise GameUiError(f"compteur de missions illisible après {COUNTER_WAIT_SECONDS:g} s ({detail}), transport vers {target} suspendu")

    async def _room(self, target: str | None = None) -> tuple[int, str]:
        count = await self._transport_count(target) if target else await self.page.evaluate(MISSIONS_COUNT_JS)
        if not count:
            return 999, ""  # comportement propre à Fleet Save
        self.bot.slots.set_seen(count[0], count[1])
        return allowance(self.bot, self.feature_id, count[0], count[1])

    async def _pick_target(self, target: str, coords: str) -> bool:
        """Clique sur la planète dans « Vos colonies » ; sinon tape son adresse dans « Cible »."""
        page = self.page
        button = page.locator("main button:visible", has_text=target).filter(has_text=coords)
        if await button.count():
            await self._guard()
            await human.click(page, button.first, self.settings)
            await asyncio.sleep(BLOCK_GAP_SECONDS)
            if await self._target_set(coords):
                return True
        return await self._fill_target(coords) and await self._target_set(coords)

    async def _target_set(self, coords: str) -> bool:
        end = time.monotonic() + PAGE_WAIT_SECONDS / 2
        wanted = coords.replace(" ", "").upper()
        while time.monotonic() < end:
            value = await self.page.evaluate(TARGET_VALUE_JS)
            if value and value.replace(" ", "").upper() == wanted:
                return True
            await asyncio.sleep(0.25)
        return False

    async def _fill_cargo(self, wanted: dict[str, int]) -> None:
        page = self.page
        for name in RESOURCES:
            field = page.get_by_label(f"Cargaison : {name}", exact=True)
            if not await field.count():
                raise GameUiError(f"champ « Cargaison : {name} » introuvable")
            await self._guard()
            await human.click(page, field.first, self.settings)
            await field.first.fill(str(wanted.get(name, 0)) if wanted.get(name) else "")

    async def _cargo_values(self, wanted: dict[str, int]) -> dict[str, int]:
        """Cargaison réellement saisie (le jeu peut la plafonner à la soute) : c'est ce qui part."""
        out: dict[str, int] = {}
        for name in RESOURCES:
            raw = await self.page.get_by_label(f"Cargaison : {name}", exact=True).first.input_value()
            try:
                value = int(parse_amount(raw)) if raw.strip() else 0
            except ValueError:
                value = 0
            if value > 0:
                out[name] = min(value, wanted.get(name, value))
        return out

    async def _stock_debited(self, before: dict, rates: dict, at: float, sent: dict[str, int]) -> bool:
        """Le plus gros envoi doit avoir baissé le stock de la donneuse (la production seule ne l'explique pas)."""
        if not sent:
            self._debit_note = "aucune cargaison à vérifier"
            return False
        key = max(sent, key=lambda k: sent[k])
        if before.get(key) is None:
            self._debit_note = f"stock initial de {key} illisible"
            return False
        end = time.monotonic() + 8.0
        now = None
        while time.monotonic() < end:
            now = (await self._stocks()).get(key)
            if now is not None and debit_seen(before[key], now, sent[key], rates.get(key, 0.0), time.monotonic() - at):
                return True
            await asyncio.sleep(0.3)
        last = "illisible" if now is None else str(now)
        rate = f"{rates[key]:.1f}/s" if key in rates else "inconnue"
        self._debit_note = (f"{key} avant {before[key]}, dernière lecture {last}, envoi attendu {sent[key]}, "
                            f"production estimée {rate}, contrôle sur 8 s")
        return False

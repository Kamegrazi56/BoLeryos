"""Protection des vaisseaux sélectionnés sur les deux colonies de la liaison."""

from __future__ import annotations

import asyncio
import math
import re
import time
from datetime import datetime

from playwright.async_api import Error as BrowserError

from . import human, planning
from .attacks import incoming_attacks
from .constructions import MODE_ORDER, mode_of
from .fleet_save import cargo, combat_departure, new_deployment, reduced_cargo, reserve_needed
from .fleet_save_routes import LEAD, Route, allowed, choose, local
from .fleets import MAX_RECALLS, FleetError, when
from .transporter import TRAVEL_TIME_JS, parse_travel
from .fleet_save_settings import SaveSettings, SaveStore
from .numbers import norm, parse_amount
from .planets import GameUiError, Interrupted
from .queue_clock import READ_QUEUE_JS
from .roi_reader import READ_ROI_CARDS_JS
from .slots import MISSIONS_COUNT_JS
from .transport_ships import HOLD_JS, SHIP_ROWS_JS, parse_available, parse_volume
from .transporter import PAGE_WAIT_SECONDS, TARGET_CHECK_SECONDS, TARGET_FULL_JS, TransportPass
from .transports import RESOURCES


# La page conserve des formulaires masqués. Vérifier la sélection et cliquer
# dans la même exécution pour éviter un changement de mission entre les deux.
DEPLOYMENT_JS = """launch => {
  const visible = selector => [...document.querySelectorAll(selector)].filter(e => e.getClientRects().length);
  const selected = (cls, label) => {
    const buttons = visible('button.operations-' + cls + '.selected');
    return buttons.length === 1 && buttons[0].textContent.trim().toLowerCase() === label;
  };
  if (!selected('vector', 'flotte') || !selected('mission', 'déploiement')) return false;
  const buttons = visible('main #raid-launch-btn');
  if (buttons.length !== 1) return false;
  if (launch) {
    if (buttons[0].matches(':disabled, [aria-disabled="true"]')) return false;
    buttons[0].click();
  }
  return true;
}"""

# Kael : quand le carburant ne tient plus, le coût de transfert est remplacé par un tiret.
FUEL_FULL_JS = r"""() => /soute\s+insuffisante\s+pour\s+le\s+carburant/i.test(
  document.querySelector('main')?.innerText || '')"""

# Relever uniquement les champs du vol et les avertissements visibles, sans copier toute la page.
REFUSAL_JS = r"""() => {
  const main = document.querySelector('main');
  if (!main) return {messages: [], fields: []};
  const go = main.querySelector('#raid-launch-btn');
  const alerts = [...main.querySelectorAll('[role="alert"]')].filter(e => e.getClientRects().length);
  const warnings = main.innerText.split(/\n/).filter(t =>
    /insuffis|manqu|impossible|dépass|refus|bloqu|ne peut|plein|indisponible|invalide/i.test(t));
  const messages = [...alerts.map(e => e.innerText), go?.title, ...warnings]
    .filter(Boolean).map(t => t.replace(/\s+/g, ' ').trim().slice(0, 130));
  const fields = [...main.querySelectorAll('input[aria-label]')]
    .filter(e => e.getClientRects().length && /^(Quantité |Cargaison : )/.test(e.getAttribute('aria-label')))
    .map(e => [e.getAttribute('aria-label'), e.value]);
  return {messages: [...new Set(messages)].slice(0, 3), fields};
}"""


class LaunchRefused(GameUiError):
    """Refus avant tout clic, sans ambiguïté sur le départ."""


class CargoLimited(Exception):
    """Le jeu a diminué une quantité pendant le remplissage."""

    def __init__(self, wanted: dict[str, int]) -> None:
        super().__init__("cargaison plafonnée")
        self.wanted = wanted


def quantities(values: dict) -> str:
    return ", ".join(f"{key} {value}" for key, value in values.items() if value) or "aucune"


# La liste des colonies donne les stocks sans l'arrondi du bandeau (ex. 3,919 G).
STOCK_JS = r"""
(address) => {
  const panel = document.querySelector('[data-testid="planet-utility-scroll"]');
  const result = {};
  let here = false;
  for (const el of panel?.querySelectorAll('[aria-label]') || []) {
    const text = el.getAttribute("aria-label").replace(/\s+/g, " ").trim();
    if (el.tagName === "BUTTON" && / [A-Z]\d\d \d\d \d\d$/.test(text)) here = text === address;
    const match = /^(FER|CRISTAL|ÉTHER)\s*:\s*([\d ]+)$/i.exec(text);
    if (here && match) result[match[1].toUpperCase()] = match[2];
  }
  return result;
}
"""


class FleetSavePass(TransportPass):
    feature_id = "fleet_save"

    def __init__(self, bot) -> None:
        super().__init__(bot)
        self.config = SaveStore(self.settings.data_dir)
        self.uncertain: set[str] = set()

    def planets(self) -> dict[str, str]:
        return {p["name"]: p["coords"] for p in self.bot.supervisor.scanned_planets if p.get("coords")}

    def active(self) -> bool:
        return (self.bot.scheduler.on and self.bot.scheduler.store.get(self.feature_id)["enabled"]
                and not self.bot.feature_pause(self.feature_id))

    def reason(self, s: SaveSettings, threat: bool, manual: bool) -> str | None:
        hours = planning.DEFAULT_SETTINGS if self.bot.scheduler.store.ignores_planning(self.feature_id) else self.bot.planning.get()
        return combat_departure(datetime.now(planning.TIMEZONE), hours, s.play,
                                bot_on=self.active(), threatened=threat, manual=manual)

    async def run_pass(self, manual: str = "", attacks: list[dict] | None = None,
                       movements: list[dict] | None = None, requested: float | None = None,
                       single: bool = False) -> str:
        s = self.config.settings
        if not s:
            return self.config.error or "Choisissez les planètes et les vaisseaux dans Fleet Save."
        if not manual and not self.active():
            return "Fleet Save en pause"
        planets = self.planets()
        scope = s.planets or list(planets)
        if len(scope) < 2 or len({planets.get(p) for p in scope if p in planets}) != len(scope):
            return "Relancez le scan des planètes."
        if not s.planets and not self._open_now():
            return "Départ suspendu — bot arrêté ou hors planning."
        if manual and manual not in scope:
            return "Liaison inconnue, relancez le scan des planètes."
        emergency = attacks is not None
        try:
            if movements is None:
                movements = await self.bot.attack_alert._read()
            if not emergency and (not manual or not s.planets):
                attacks = incoming_attacks(movements, set(planets.values()))
            threats = {a["destination"]["coords"] for a in attacks or []}
            origins = [manual] if manual else sorted(scope, key=lambda p: planets[p] not in threats)
            notes = []
            for origin in origins:
                targets = [p for p in scope if p != origin and planets[p] not in threats]
                threat = planets[origin] in threats
                if emergency and not threat:
                    continue
                if not targets:
                    notes.append(f"{origin} — aucune destination hors attaque")
                    continue
                reason = self.reason(s, threat, bool(manual))
                if not reason and not s.carriers:
                    notes.append(f"{origin} en créneau de jeu")
                    continue
                detail = await self._departure(s, origin, targets, reason, movements, requested, single)
                notes.append(f"{origin} — {detail}")
                if threat and not detail.endswith("(attaque)"):
                    self.bot.log(f"Fleet Save sous attaque : {notes[-1]}", "warn", event=True, kind="failure")
            return " · ".join(notes)
        except (GameUiError, Interrupted, BrowserError) as exc:
            detail = "navigateur indisponible" if isinstance(exc, BrowserError) else str(exc)
            self.bot.log(f"Fleet Save interrompu : {detail}", "warn", event=True,
                         kind="info" if isinstance(exc, Interrupted) else "failure")
            return f"Fleet Save interrompu : {detail}"

    async def _construction(self, origin: str, minutes: int) -> dict[str, int]:
        b = self.bot.builder
        cfg = self.bot.constructions.get()
        lines = b._lines_for(origin, cfg["queue"], b._targets(cfg))
        if not lines or not self.bot.scheduler.store.get("constructions")["enabled"]:
            return {}
        if self.bot.feature_pause("constructions"):
            return {}
        strict = mode_of(cfg.get("modes", {}), origin) == MODE_ORDER
        await b._planet(origin, lines, after_transport=True, strict=strict)
        await b._remember(origin)
        end = b._states.get(origin, {}).get("end")
        if not reserve_needed(datetime.now(planning.TIMEZONE), self.bot.planning.get(), end, minutes):
            return {}
        pending = (await b._eval(READ_QUEUE_JS)).get("building", {})
        for line in lines:
            key = line["building"]
            if norm(pending.get("name", "")) == norm(b._labels[key]) and pending["level"] >= line["level"]:
                continue
            await b._open_page(b._pages[key])
            # « File pleine » remplace le bouton, mais la carte garde son titre et ses coûts.
            cards = await b.page.evaluate(READ_ROI_CARDS_JS, [norm(b._labels[key])])
            if len(cards) != 1 or cards[0]["level"] is None:
                raise GameUiError(f"niveau de {b._labels[key]} illisible")
            card = cards[0]
            if card["level"] + card["pending"] >= line["level"]:
                continue
            if not card["costs"]:
                raise GameUiError(f"coût de {b._labels[key]} absent")
            try:
                return {k: math.ceil(parse_amount(v)) for k, v in card["costs"].items()}
            except ValueError as exc:
                raise GameUiError(f"coût de {b._labels[key]} illisible") from exc
        return {}

    async def _open_deployment(self) -> None:
        await self._goto("operations?method=FLEET")
        option = self.page.locator("button.operations-mission:visible", has_text=re.compile(r"^\s*Déploiement\s*$", re.I))
        try:
            await option.wait_for(timeout=PAGE_WAIT_SECONDS * 1000)
            await self._guard()
            if not await option.is_enabled():
                raise GameUiError("mission Déploiement indisponible")
            await human.click(self.page, option, self.settings)
            await self.page.locator('main input[aria-label="Cargaison : Fer"]:visible').wait_for(
                timeout=PAGE_WAIT_SECONDS * 1000)
        except BrowserError as exc:
            raise GameUiError("mission Déploiement indisponible ou ambiguë") from exc
        await self._check_deployment()

    async def _check_deployment(self, *, launch: bool = False) -> None:
        if not await self.page.evaluate(DEPLOYMENT_JS, launch):
            raise GameUiError("mission Flotte › Déploiement non confirmée, départ bloqué")

    async def _departure(self, s: SaveSettings, origin: str, targets: list[str], reason: str | None,
                         movements: list[dict], requested: float | None, single: bool) -> str:
        if origin in self.uncertain:
            return "départ incertain, vérifiez le jeu puis enregistrez les réglages"
        if self.config.settings != s or (reason != "manuel" and not self.active()):
            raise Interrupted("bot arrêté ou réglages modifiés")
        await self._open_deployment()
        await self._select_planet(origin)
        await self._settle(origin)
        names = s.carriers + (s.combat if reason else [])
        counts = await self._counts(names)
        if not counts:
            return "aucun vaisseau sélectionné disponible"
        keep = {}
        if counts.keys() & set(s.carriers) and reason != "attaque":
            keep = await self._construction(origin, s.minutes)
            await self._open_deployment()
            await self._select_planet(origin)
            await self._settle(origin)
            counts = await self._counts(names)
            if not counts:
                return "flotte indisponible"
        room, why = await self._room()
        if not room:
            return f"aucune place de mission ({why})"
        if single:
            counts = {name: 1 for name in counts}
        route = None
        if not s.planets:
            route = await self._route(s, origin, targets, counts, keep, movements, requested, reason)
            if not route:
                return self._alert(origin, "aucun trajet ou rappel compatible, flotte à quai")
            await self._open_deployment()
            await self._select_planet(origin)
            await self._settle(origin)
        target = route.target if route else targets[0]
        return await self._send(s, origin, target, reason, counts, keep, movements, route, requested)

    async def _send(self, s: SaveSettings, origin: str, target: str, reason: str | None, counts: dict,
                    keep: dict, movements: list[dict], route: Route | None, requested: float | None) -> str:
        coords = self.planets().get(target)
        if not coords or not await self._pick_target(target, coords):
            return "destination refusée"
        for name, count in counts.items():
            await self._set_quantity(name, count)
        try:
            sent = await self._prepare(counts, s, keep, reason)
        except LaunchRefused as exc:
            return f"lancement bloqué — {exc}"
        if await self._left_planet(origin) or not await self._target_set(coords):
            raise Interrupted("départ ou destination modifiés")
        result = await self._launch_save(s, origin, target, sent, reason, counts, movements, route, requested)
        return f"vers {target} — {result}"

    async def _counts(self, names: list[str]) -> dict[str, int]:
        available = parse_available(await self.page.evaluate(SHIP_ROWS_JS))
        return {name: available[name] for name in names if available.get(name)}

    async def _prepare(self, counts: dict, s: SaveSettings, keep: dict, reason: str | None) -> dict:
        await asyncio.sleep(0.3)
        room = parse_volume((await self.page.evaluate(HOLD_JS))["free"])
        stocks = await self._stocks()
        if not room or any(stocks.get(k) is None for k in RESOURCES):
            raise GameUiError("soute ou stocks illisibles")
        planet = await self._current_planet()
        raw = await self.page.evaluate(STOCK_JS, f"{planet} {self.planets().get(planet)}")
        available = {}
        for key in RESOURCES:
            shown = int(stocks[key])
            tolerance = 500000 if shown >= 10**9 else 500 if shown >= 10**6 else 0
            exact = int(parse_amount(raw[key.upper()])) if key.upper() in raw else None
            if exact is not None and abs(shown - exact) <= tolerance:
                available[key] = exact
            else:
                available[key] = max(0, shown - tolerance)
        wanted = cargo(available, room, keep, reserve=bool(keep))
        if not counts.keys() & set(s.carriers) and reason != "attaque" and wanted:
            wanted = {max(wanted, key=wanted.get): 1}
        if not wanted:
            raise LaunchRefused("aucune ressource disponible après réserve")
        return await self._prepare_cargo(wanted, reason == "attaque")

    async def _prepare_cargo(self, wanted: dict[str, int], urgent: bool) -> dict[str, int]:
        retries = 5
        while True:
            try:
                return await self._try_cargo(wanted, urgent)
            except CargoLimited as exc:
                volume = sum(exc.wanted.values()) // 2
                if not volume or not retries:
                    raise await self._refusal("cargaison modifiée malgré la réduction", exc.wanted) from exc
                retries -= 1
                wanted = reduced_cargo(exc.wanted, volume)
                self.bot.log(f"Fleet Save : cargaison plafonnée, nouvel essai avec {volume} unités.", event=True)

    async def _try_cargo(self, wanted: dict[str, int], urgent: bool) -> dict[str, int]:
        await self._fill_cargo(wanted)
        go = self.page.locator("main #raid-launch-btn:visible")
        if not await self.page.evaluate(FUEL_FULL_JS):
            ready, why = await self._ready(wanted, go)
            # Le calcul du carburant peut arriver après le premier contrôle.
            if ready:
                return ready
            if why or not await self.page.evaluate(FUEL_FULL_JS):
                raise await self._refusal(why, wanted)
        wanted = await self._make_fuel_space(wanted, urgent)
        ready, why = await self._ready(wanted, go)
        if not ready:
            raise await self._refusal(why, wanted)
        return ready

    async def _refusal(self, why: str, wanted: dict) -> LaunchRefused:
        state = await self.page.evaluate(REFUSAL_JS)
        shown = {}
        for label, raw in state["fields"]:
            try:
                value = int(parse_amount(raw)) if raw.strip() else 0
            except ValueError:
                value = "illisible"
            shown[label.removeprefix("Cargaison : ").removeprefix("Quantité ")] = value
        detail = " · ".join(state["messages"]) or "aucun avertissement reconnu"
        return LaunchRefused(f"{why or 'bouton de lancement indisponible'} — {detail} "
                             f"(demandé {quantities(wanted)}, saisi {quantities(shown)})")

    async def _make_fuel_space(self, wanted: dict[str, int], urgent: bool) -> dict[str, int]:
        """Cherche un volume accepté par le jeu, sans modifier la flotte ni lancer la mission."""
        low, high = 0, sum(wanted.values())
        current = wanted
        # Recherche bornée pour les grandes soutes. Sous attaque, partir dès le premier accord.
        for attempt in range(10):
            if high - low <= 1:
                break
            volume = 1 if attempt == 1 and not low else (low + high) // 2
            candidate = reduced_cargo(wanted, volume)
            await self._fill_cargo(candidate)
            current = candidate
            if await self.page.evaluate(FUEL_FULL_JS):
                high = volume
            else:
                low = volume
                if urgent:
                    break
        if not low:
            raise await self._refusal("soute insuffisante pour le carburant même avec une seule unité", wanted)
        best = reduced_cargo(wanted, low)
        if best != current:
            await self._fill_cargo(best)
        self.bot.log(f"Fleet Save : cargaison réduite de {sum(wanted.values())} à {low} unités pour le carburant.",
                     event=True)
        return best

    async def _read_cargo(self) -> dict[str, int]:
        fields = self.page.locator('main input[aria-label^="Cargaison : "]:visible')
        rows = await fields.evaluate_all(
            "nodes => nodes.map(n => [n.getAttribute('aria-label').slice('Cargaison : '.length), n.value])")
        if len(rows) != len(RESOURCES) or {key for key, _ in rows} != set(RESOURCES):
            raise LaunchRefused("champs de cargaison incomplets ou ambigus")
        try:
            return {key: int(parse_amount(raw)) if raw.strip() else 0 for key, raw in rows}
        except ValueError as exc:
            raise LaunchRefused("quantité de cargaison illisible") from exc

    async def _check_cargo(self, expected: dict, wanted: dict) -> None:
        actual = await self._read_cargo()
        if any(value < 0 or value > expected[key] for key, value in actual.items()):
            raise await self._refusal("cargaison modifiée", wanted)
        if actual != expected:
            raise CargoLimited(wanted)

    async def _fill_cargo(self, wanted: dict[str, int]) -> None:
        # Repartir des valeurs réelles et libérer de la place avant les ajouts.
        expected = await self._read_cargo()
        for key in sorted(RESOURCES, key=lambda k: min(0, wanted.get(k, 0) - expected[k])):
            qty = wanted.get(key, 0)
            if qty == expected[key]:
                continue
            await self._guard()
            field = self.page.get_by_label(f"Cargaison : {key}", exact=True).filter(visible=True)
            await field.fill(str(qty) if qty else "", timeout=3000)
            expected[key] = qty
            # Sur Kael, une saisie peut aussi modifier les autres ressources.
            await self._check_cargo(expected, wanted)
        await asyncio.sleep(TARGET_CHECK_SECONDS)
        await self._check_cargo(expected, wanted)

    async def _verify_form(self, counts: dict, sent: dict) -> None:
        """Une sélection résiduelle ou plafonnée par le jeu ne doit pas partir."""
        fields = await self.page.locator('main input[aria-label]:visible').evaluate_all(
            "nodes => nodes.map(n => [n.getAttribute('aria-label'), n.value])")
        expected = {f"Quantité {name}": qty for name, qty in counts.items()}
        expected.update({f"Cargaison : {name}": qty for name, qty in sent.items()})
        try:
            actual = {label: parse_amount(raw) for label, raw in fields
                      if label.startswith(("Quantité ", "Cargaison : ")) and raw.strip()}
        except ValueError as exc:
            raise await self._refusal("quantité illisible", sent) from exc
        if {k: v for k, v in actual.items() if v} != expected:
            raise await self._refusal(f"composition ou cargaison modifiée (vaisseaux prévus {quantities(counts)})", sent)

    async def _confirm_deployment(self, before: list[dict], origin: str, target: str, units: int) -> bool:
        """Dernier contrôle en lecture seule après le clic, jamais de deuxième lancement."""
        try:
            after = await self.bot.attack_alert._read()
        except (GameUiError, BrowserError):
            self.bot.log("Fleet Save : Capteurs indisponibles après le départ.", "warn", event=True)
            return False
        planets = self.planets()
        if origin not in planets or target not in planets:
            return False
        if not new_deployment(before, after, planets[origin], planets[target], units):
            return False
        self.bot.log(f"Fleet Save : déploiement de {origin} vers {target} confirmé par les Capteurs.", event=True)
        return True

    async def _launch_save(self, s: SaveSettings, origin: str, target: str, sent: dict,
                           reason: str | None, counts: dict, movements: list[dict],
                           route: Route | None, requested: float | None) -> str:
        before = await self.page.evaluate(MISSIONS_COUNT_JS)
        stocks, rates, at = await self._stocks_timed()
        await self._guard()
        if self.config.settings != s or self.reason(s, reason == "attaque", reason == "manuel") != reason:
            raise Interrupted("réglages ou créneau modifiés")
        if reason != "manuel" and not self.active():
            raise Interrupted("bot arrêté")
        await self._verify_form(counts, sent)
        if await self.page.evaluate(FUEL_FULL_JS):
            raise await self._refusal("soute insuffisante pour le carburant", sent)
        if await self.page.evaluate(TARGET_FULL_JS):
            raise await self._refusal("hangars de destination pleins", sent)
        if route:
            await self._validate_route(route, s, counts, requested, reason)
        self.uncertain.add(origin)
        try:
            await self._check_deployment(launch=True)
        except GameUiError:
            self.uncertain.discard(origin)
            raise
        await asyncio.sleep(0.7)
        after = await self.page.evaluate(MISSIONS_COUNT_JS)
        recall_note = ""
        if route and route.recall:
            recall_note = await self._register_return(origin, route, movements, sum(counts.values()))
        else:
            confirmed = before and after and after[0] > before[0]
            if (not confirmed and not await self._stock_debited(stocks, rates, at, sent)
                    and not await self._confirm_deployment(movements, origin, target, sum(counts.values()))):
                raise GameUiError(f"départ de {origin} non confirmé (missions avant {before}, après {after}, "
                                  f"{self._debit_note}, départ non identifié dans les Capteurs), "
                                  "vérifiez les missions avant de réenregistrer")
        self.uncertain.discard(origin)
        note = recall_note + f"{sum(counts.values())} vaisseau(x) en vol ({reason or 'ressources'})"
        self.bot.log(f"Fleet Save de {origin} vers {target} : {note}, {sent}.", event=True, kind="launch")
        return note

    def _open_now(self) -> bool:
        return self.bot.scheduler.on and planning.state(self.bot.planning.get())["active"]

    def _alert(self, origin: str, message: str) -> str:
        self.bot.log(f"Fleet Save — {origin} : {message}", "warn", event=True, kind="attention")
        return message

    def _deadline(self, s: SaveSettings, counts: dict, reason: str | None) -> float | None:
        if reason == "attaque" or not set(counts).intersection(s.combat):
            return None
        start = planning.state(s.play)["next"]
        return start.timestamp() if start else None

    async def _probe(self, target: str, coords: str, counts: dict, resource: str) -> Route | None:
        if not await self._pick_target(target, coords):
            return None
        for name, count in counts.items():
            await self._set_quantity(name, count)
        try:
            await self._fill_cargo({resource: 1})
            await self._verify_form(counts, {resource: 1})
        except (CargoLimited, LaunchRefused):
            return None
        if await self.page.evaluate(FUEL_FULL_JS) or await self.page.evaluate(TARGET_FULL_JS):
            return None
        await self._check_deployment()
        seconds = parse_travel(await self.page.evaluate(TRAVEL_TIME_JS))
        return Route(target, seconds) if seconds and await self._target_set(coords) else None

    async def _route(self, s: SaveSettings, origin: str, targets: list[str], counts: dict, keep: dict,
                     movements: list[dict], requested: float | None, reason: str | None) -> Route | None:
        planets = self.planets()
        stocks = await self._stocks()
        surplus = {key: (stocks.get(key) or 0) - keep.get(key, 0) for key in RESOURCES}
        resource = max(surplus, key=surplus.get)
        if surplus[resource] < 1:
            return None
        routes = []
        for target in targets:
            if not self._open_now() or self.config.settings != s or (reason != "manuel" and not self.active()):
                raise Interrupted("bot arrêté, hors planning ou réglages modifiés")
            route = await self._probe(target, planets[target], counts, resource)
            if route:
                routes.append(route)
                if reason == "attaque" and not requested and allowed(self.bot.planning.get(), time.time() + route.seconds):
                    break
        # Ne jamais programmer un rappel qui pourrait viser un autre déploiement.
        occupied = {name for name in targets if self._same_route(movements, origin, name)}
        store = self.bot.fleets
        if len(store.pending()) >= MAX_RECALLS:
            occupied.update(targets)
        return choose(routes, self.bot.planning.get(), time.time(), self._deadline(s, counts, reason),
                      requested, store.margin(), occupied)

    def _same_route(self, movements: list[dict], origin: str, target: str) -> list[dict]:
        planets = self.planets()
        return [m for m in movements if m["kind"] == "Déploiement"
                and m["origin"].get("coords") == planets[origin]
                and m["destination"].get("coords") == planets[target]]

    async def _validate_route(self, route: Route, s: SaveSettings, counts: dict,
                              requested: float | None, reason: str | None) -> None:
        await self._check_deployment()
        seconds = parse_travel(await self.page.evaluate(TRAVEL_TIME_JS))
        if not seconds or not self._open_now():
            raise Interrupted("durée illisible ou départ hors planning")
        now = time.time()
        store = self.bot.fleets
        hours = self.bot.planning.get()
        deadline = self._deadline(s, counts, reason)
        if not route.recall:
            final = choose([Route(route.target, seconds)], hours, now, deadline, requested, store.margin(), {route.target})
            if final:
                return
        elif (now + LEAD < route.recall < now + 2 * (seconds - LEAD)
              and allowed(hours, route.recall) and allowed(hours, route.recall - store.margin() - 10)
              and len(store.pending()) < MAX_RECALLS and (requested or not deadline or route.recall <= deadline)):
            return
        raise Interrupted("durée ou planning modifié, départ annulé")

    async def _register_return(self, origin: str, route: Route, before: list[dict], units: int) -> str:
        planets = self.planets()
        try:
            after = await self.bot.attack_alert._read()
            matches = self._same_route(after, origin, route.target)
            if (not route.recall or len(matches) != 1 or not matches[0].get("arrival_at")
                    or not new_deployment(before, after, planets[origin], planets[route.target], units)
                    or matches[0]["arrival_at"] < (route.recall + time.time()) / 2 + 60):
                raise GameUiError("nouveau déploiement non identifié ou trajet trop court")
            store = self.bot.fleets
            store.set_snapshot(after)
            store.add(matches[0]["id"], local(route.recall).isoformat(timespec="seconds")[:19], fleet_save=True)
            self.bot.scheduler.wake("fleets")
            return f"retour programmé le {when(route.recall)} — "
        except (GameUiError, FleetError, BrowserError, Interrupted) as exc:
            self._alert(origin, "départ possible sans rappel programmé, vérifiez les Capteurs immédiatement")
            raise GameUiError(f"rappel non programmé après le clic, vérifiez le vol ({exc})") from exc

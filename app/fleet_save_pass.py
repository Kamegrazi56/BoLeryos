"""Protection des vaisseaux sélectionnés sur les deux colonies de la liaison."""

from __future__ import annotations

import asyncio
import math
from datetime import datetime

from playwright.async_api import Error as BrowserError

from . import human, planning
from .attacks import incoming_attacks
from .constructions import MODE_ORDER, mode_of
from .fleet_save import cargo, combat_departure, new_transport, reduced_cargo, reserve_needed
from .fleet_save_settings import SaveSettings, SaveStore
from .numbers import norm, parse_amount
from .planets import GameUiError, Interrupted
from .queue_clock import READ_QUEUE_JS
from .roi_reader import READ_ROI_CARDS_JS
from .slots import MISSIONS_COUNT_JS
from .transport_ships import HOLD_JS, SHIP_ROWS_JS, parse_available, parse_volume
from .transporter import LAUNCH_IDS, TARGET_CHECK_SECONDS, TARGET_FULL_JS, TransportPass
from .transports import RESOURCES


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
                       movements: list[dict] | None = None) -> str:
        s = self.config.settings
        if not s:
            return self.config.error or "Choisissez les planètes et les vaisseaux dans Fleet Save."
        if not manual and not self.active():
            return "Fleet Save en pause"
        planets = self.planets()
        if not set(s.planets) <= planets.keys() or len({planets[p] for p in s.planets}) != 2:
            return "Liaison inconnue, relancez le scan des planètes."
        emergency = attacks is not None
        try:
            if movements is None:
                movements = await self.bot.attack_alert._read()
            if not manual and not emergency:
                attacks = incoming_attacks(movements, set(planets.values()))
            threats = {a["destination"]["coords"] for a in attacks or []}
            origins = [manual] if manual else sorted(s.planets, key=lambda p: planets[p] not in threats)
            notes = []
            for origin in origins:
                target = next(p for p in s.planets if p != origin)
                threat = planets[origin] in threats
                if emergency and not threat:
                    continue
                if planets[target] in threats:
                    notes.append(f"{target} sous attaque, destination écartée")
                    continue
                reason = self.reason(s, threat, bool(manual))
                if not reason and not s.carriers:
                    notes.append(f"{origin} en créneau de jeu")
                    continue
                detail = await self._departure(s, origin, target, reason, movements)
                notes.append(f"{origin} → {target} : {detail}")
                if threat and not detail.endswith("(attaque)"):
                    self.bot.log(f"Fleet Save sous attaque : {notes[-1]}", "warn", event=True)
            return " · ".join(notes)
        except (GameUiError, Interrupted, BrowserError) as exc:
            detail = "navigateur indisponible" if isinstance(exc, BrowserError) else str(exc)
            self.bot.log(f"Fleet Save interrompu : {detail}", "warn", event=True)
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

    async def _departure(self, s: SaveSettings, origin: str, target: str, reason: str | None,
                         movements: list[dict]) -> str:
        if origin in self.uncertain:
            return "départ incertain, vérifiez le jeu puis enregistrez les réglages"
        if self.config.settings != s or (reason != "manuel" and not self.active()):
            raise Interrupted("bot arrêté ou réglages modifiés")
        await self._open_transport("FLEET")
        await self._select_planet(origin)
        await self._settle(origin)
        names = s.carriers + (s.combat if reason else [])
        counts = await self._counts(names)
        if not counts:
            return "aucun vaisseau sélectionné disponible"
        keep = {}
        if counts.keys() & set(s.carriers) and reason != "attaque":
            keep = await self._construction(origin, s.minutes)
            await self._open_transport("FLEET")
            await self._select_planet(origin)
            await self._settle(origin)
            counts = await self._counts(names)
            if not counts:
                return "flotte indisponible"
        room, why = await self._room()
        if not room:
            return f"aucune place de mission ({why})"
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
        return await self._launch_save(s, origin, target, sent, reason, counts, movements)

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
        go = self.page.locator(LAUNCH_IDS["FLEET"])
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
            field = self.page.get_by_label(f"Cargaison : {key}", exact=True)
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

    async def _confirm_transport(self, before: list[dict], origin: str, target: str, units: int) -> bool:
        """Dernier contrôle en lecture seule après le clic, jamais de deuxième lancement."""
        try:
            after = await self.bot.attack_alert._read()
        except (GameUiError, BrowserError):
            self.bot.log("Fleet Save : Capteurs indisponibles après le départ.", "warn", event=True)
            return False
        planets = self.planets()
        if origin not in planets or target not in planets:
            return False
        if not new_transport(before, after, planets[origin], planets[target], units):
            return False
        self.bot.log(f"Fleet Save : transport de {origin} vers {target} confirmé par les Capteurs.", event=True)
        return True

    async def _launch_save(self, s: SaveSettings, origin: str, target: str, sent: dict,
                           reason: str | None, counts: dict, movements: list[dict]) -> str:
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
        self.uncertain.add(origin)
        await human.click(self.page, self.page.locator(LAUNCH_IDS["FLEET"]).first, self.settings)
        await asyncio.sleep(0.7)
        after = await self.page.evaluate(MISSIONS_COUNT_JS)
        confirmed = before and after and after[0] > before[0]
        if (not confirmed and not await self._stock_debited(stocks, rates, at, sent)
                and not await self._confirm_transport(movements, origin, target, sum(counts.values()))):
            raise GameUiError(f"départ de {origin} non confirmé, vérifiez les missions avant de réenregistrer")
        self.uncertain.discard(origin)
        note = f"{sum(counts.values())} vaisseau(x) en vol ({reason or 'ressources'})"
        self.bot.log(f"Fleet Save de {origin} vers {target} : {note}, {sent}.", event=True, kind="launch")
        return note

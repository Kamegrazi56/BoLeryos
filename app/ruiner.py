"""Recyclage des ruines : déclenché par le pop-up « Nouvelle vague détectée », le bouton manuel ou Discord.

Une vague signalée devient la « vague à traiter » (`pending`). Le passage :
  1. cherche toutes les ruines (onglet Galaxie › Secteurs, filtre « Ruines ») ;
  2. regarde, planète par planète, les recycleurs en stock et le temps de trajet vers chaque ruine ;
  3. donne à chaque ruine la planète la plus proche qui arrive avant l'expiration (marge réglable) ;
  4. lance les flottes de recyclage : nombre réglé ou bouton « Max » du jeu, limité par le maximum de la ruine et le plafond
     de l'événement.
L'état de la vague est gardé à chaque ruine traitée : un passage interrompu reprend sans relancer deux fois la même ruine.
"""

from __future__ import annotations

import time
from datetime import datetime

from .planets import GameUiError, Interrupted
from .planning import TIMEZONE, local_date
from .ruin_pages import RuinPages
from .ruins import (PENDING_MAX_AGE, UNITS, arrives_in_time, assign_planets, check_allowed, expected_window, is_wave_popup,
                    next_check_at, parse_popup)

EVENT_RECHECK_SECONDS = 2 * 3600  # carte de l'événement introuvable (terminé ?) : on relit la page de temps en temps, sans chercher de ruines
RETRY_SECONDS = 120  # vague pas finie (page qui ne répond pas…) : nouvel essai
DUPLICATE_SECONDS = 10 * 60  # une vague signalée il y a moins de 10 min est la même (pop-up relu, double clic)
MAX_SCAN_TRIES = 3  # recherches sans aucune ruine avant d'abandonner la vague
MAX_ROUNDS = 2  # essais par ruine (un échec technique est repris une fois)
UNLIMITED = 10**9


def _hhmm(ts: float) -> str:
    """Heure française (HH:MM) d'un instant, quel que soit le fuseau du conteneur."""
    return datetime.fromtimestamp(ts, TIMEZONE).strftime("%H:%M")


def want_per_ruin(settings: dict, maximum: int | None, ceiling: int | None) -> int | None:
    """Nombre de recycleurs voulu pour une ruine (réglage, borné par le maximum de la ruine et le plafond de l'événement).
    None : « tout le stock » (mode Max sans aucune borne connue)."""
    wanted = settings["count"] if settings["mode"] == "count" else UNLIMITED
    capped = min([wanted] + [v for v in (maximum, ceiling) if v])
    return None if capped >= UNLIMITED else capped


class RuinPass(RuinPages):
    """Passage « Recyclage des ruines »."""

    feature_id = "ruins"

    def __init__(self, bot, store) -> None:
        super().__init__(bot)
        self.store = store
        self.reading = False  # relecture des règles de l'événement en cours (bouton de l'interface)
        self._retry_at: float | None = None
        self._next_check: float | None = None  # prochaine vérification des ruines hors vague signalée (epoch)

    # ------------------------------------------------------------------ signal d'une vague
    def enabled(self) -> bool:
        return bool(self.bot.scheduler.store.get(self.feature_id)["enabled"])

    def on_popup(self, name: str, text: str) -> bool:
        """Lecteur de fenêtres du jeu : le pop-up de vague est lu AVANT d'être fermé, seulement si la fonctionnalité est activée.
        Répond True pour que la fenêtre soit fermée (sinon elle reste, comme avant)."""
        if not is_wave_popup(text) or not self.enabled():
            return False
        self.signal("pop-up", parse_popup(text)["count"])
        return True

    def signal(self, source: str, count: int | None = None) -> str:
        """Une vague vient d'apparaître : elle passe devant les autres fonctionnalités. Renvoie une phrase pour l'interface."""
        now = time.time()
        pending = self.store.state()["pending"]
        if pending and now - pending["at"] < DUPLICATE_SECONDS:
            return f"Une vague est déjà signalée depuis {int((now - pending['at']) // 60)} min : le bot la traite."
        self.store.signal_wave(source, count, now)
        self._retry_at = now + 1  # si un passage est en cours, le suivant vient tout de suite après
        seen = f", {count} champ(s) annoncé(s)" if count else ""
        self.bot.log(f"Recyclage des ruines : vague signalée ({source}{seen}).", event=True, kind="launch")
        self.bot.scheduler.wake(self.feature_id)
        return "Vague signalée : le bot cherche les ruines et envoie les recycleurs."

    def trigger(self, source: str) -> str:
        """Bouton manuel / Discord : même effet que le pop-up. Refusé si la fonctionnalité est éteinte."""
        if not self.enabled():
            return "Le recyclage des ruines est désactivé : activez-le d'abord (onglet Fonctionnalités)."
        message = self.signal(source)
        if not self.bot.scheduler.on:
            message += " Le bot est sur OFF : il commencera dès qu'il sera sur ON."
        return message

    def next_due(self) -> float | None:
        """Prochain passage voulu : un nouvel essai si la vague n'est pas finie ; sinon la prochaine vérification (début de la
        fenêtre de la prochaine vague, puis toutes les N minutes). Jamais de réveil inutile en dehors."""
        if self.store.state()["pending"] is not None:
            return self._retry_at
        return self._next_check or time.time() + self.store.get()["check_every"] * 60

    # ------------------------------------------------------------------ passage
    async def run_pass(self) -> str:
        pending = self.store.state()["pending"]
        if pending is None:
            return await self._idle_pass()
        if time.time() - pending["at"] > PENDING_MAX_AGE:
            self.store.set_state(pending=None, wave=None)
            self._schedule_check()
            self.bot.log("Recyclage des ruines : la vague signalée est trop ancienne (ruines expirées), abandonnée.", "warn", event=True)
            return "vague trop ancienne (ruines expirées), abandonnée"
        self._retry_at = None
        try:
            return await self._work_wave(pending)
        except Interrupted as exc:
            self._retry_at = time.time() + RETRY_SECONDS
            return f"interrompu ({exc})"
        except GameUiError as exc:
            self._retry_at = time.time() + RETRY_SECONDS
            self.bot.log(f"Recyclage des ruines : {exc}.", "warn", event=True, kind="failure")
            return f"arrêté ({exc}), nouvel essai dans {RETRY_SECONDS // 60} min"

    async def _idle_pass(self) -> str:
        """Pas de vague signalée. Les règles de l'événement sont lues une fois par jour. Les ruines ne sont cherchées que dans la
        fenêtre de la prochaine vague (dernière vague + intervalle), ou tout le temps tant que la dernière vague est inconnue :
        toutes les `check_every` minutes jusqu'à ce qu'une vague apparaisse, même si le pop-up n'a pas été vu."""
        note = await self._read_rules_daily()
        s, st, now = self.store.get(), self.store.state(), time.time()
        if st["event_over_until"] and now < st["event_over_until"]:
            self._next_check = st["event_over_until"]
            return f"événement introuvable (terminé ?), pas de recherche ; page relue à {_hhmm(self._next_check)}{note}"
        window = expected_window(s, st["rules"], st["last_wave_at"])
        if not check_allowed(s, st["rules"], st["last_wave_at"], now):
            self._next_check = next_check_at(s, st["rules"], st["last_wave_at"], now)
            return f"hors de la fenêtre de la prochaine vague, prochaine vérification à {_hhmm(self._next_check)}{note}"
        try:
            found = await self.scan_ruins(None)
        except GameUiError as exc:
            self._next_check = now + RETRY_SECONDS
            self.bot.log(f"Recyclage des ruines : vérification impossible ({exc}).", "warn", event=True, kind="failure")
            return f"vérification impossible ({exc}), nouvel essai dans {RETRY_SECONDS // 60} min{note}"
        self._next_check = next_check_at(s, st["rules"], st["last_wave_at"], time.time())
        fresh = self.store.fresh(found)
        if not fresh:
            late = f" ; fenêtre dépassée depuis {int((now - window[1]) // 60)} min, vague manquée ?" if window and now > window[1] else ""
            return f"vérification : aucune nouvelle ruine, prochaine à {_hhmm(self._next_check)}{late}{note}"
        return await self._wave_found_by_search(fresh, now)

    async def _wave_found_by_search(self, found: list[str], now: float) -> str:
        """Des ruines nouvelles sont apparues sans que le pop-up ait été vu : c'est une vague, traitée tout de suite."""
        pending = self.store.signal_wave("recherche", len(found), now)
        self.store.set_state(wave={"id": pending["at"], "found": found, "scanned": True, "tries": 1, "done": {}})
        self.bot.log(f"Recyclage des ruines : vague détectée par la recherche ({len(found)} ruine(s) nouvelle(s)).", event=True, kind="launch")
        try:
            return await self._work_wave(pending)
        except (Interrupted, GameUiError) as exc:
            self._retry_at = time.time() + RETRY_SECONDS
            if isinstance(exc, GameUiError):
                self.bot.log(f"Recyclage des ruines : {exc}.", "warn", event=True, kind="failure")
            return f"arrêté ({exc}), nouvel essai dans {RETRY_SECONDS // 60} min"

    async def _read_rules_daily(self) -> str:
        """Une fois par jour, lit les règles de l'événement (cadence, plafond) ; renvoie une note pour le journal ('' sinon).
        Si la page de l'événement est introuvable (événement terminé ?), on le note et on la relit toutes les 2 h."""
        st, now = self.store.state(), time.time()
        over = st["event_over_until"]
        if st["rules_day"] == local_date() and not (over and now >= over):
            return ""
        self.store.set_state(rules_day=local_date())  # un essai par jour, même s'il échoue
        try:
            rules = await self.read_event_rules()
        except GameUiError as exc:
            if "introuvable" in str(exc):
                self.store.set_state(event_over_until=now + EVENT_RECHECK_SECONDS)
            self.bot.log(f"Recyclage des ruines : règles de l'événement non lues ({exc}).", event=True)
            return f" ; règles de l'événement non lues ({exc})"
        self.store.set_state(rules={**rules, "read_at": time.time()}, event_over_until=None)
        self.bot.log("Recyclage des ruines : règles de l'événement lues (cadence "
                     f"{rules.get('cadence_min', '?')}–{rules.get('cadence_max', '?')} min, plafond {rules.get('ceiling', '?')}).", event=True)
        return " ; règles de l'événement lues"

    async def refresh_rules(self, source: str) -> str:
        """Relit tout de suite les règles de l'événement (bouton de l'interface). Ne lève jamais : renvoie une phrase."""
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if self.reading or reason:
            return (reason or "relecture déjà en cours")[0].upper() + (reason or "relecture déjà en cours")[1:]
        self.reading = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                rules = await self.read_event_rules()
        except (Interrupted, GameUiError) as exc:
            self.bot.log(f"Recyclage des ruines : règles non lues ({exc}).", "warn", event=True, kind="failure")
            return f"Relecture impossible : {exc}"
        finally:
            self.reading = False
        self.store.set_state(rules={**rules, "read_at": time.time()}, rules_day=local_date())
        self.bot.log(f"Recyclage des ruines : règles de l'événement relues ({source}).", event=True)
        return "Règles de l'événement relues."

    # ------------------------------------------------------------------ une vague
    def _wave_state(self, pending: dict) -> dict:
        wave = self.store.state()["wave"]
        if wave and wave.get("id") == pending["at"]:
            return wave
        return {"id": pending["at"], "found": [], "scanned": False, "tries": 0, "done": {}}

    def _save_wave(self, wave: dict) -> None:
        self.store.set_state(wave=wave)

    async def _work_wave(self, pending: dict) -> str:
        settings, wave = self.store.get(), self._wave_state(pending)
        if not wave["scanned"]:
            found = await self.scan_ruins(pending.get("count"))
            wave.update(found=found, scanned=bool(found), tries=wave["tries"] + 1)
            self._save_wave(wave)
            self.bot.log(f"Recyclage des ruines : {len(found)} ruine(s) trouvée(s) sur la carte.", event=True)
            if not found:
                return self._no_ruin(wave)
        todo = [a for a in self.store.fresh(wave["found"]) if a not in wave["done"]]  # déjà traitées récemment : on les laisse
        if todo:
            await self._recycle_all(settings, wave, todo)
        failed = [a for a, d in wave["done"].items() if d["status"] == "failed"]
        if failed and wave.get("rounds", 0) < MAX_ROUNDS - 1:  # échec technique : une nouvelle tentative, les autres ruines sont déjà faites
            wave["rounds"] = wave.get("rounds", 0) + 1
            for address in failed:
                del wave["done"][address]
            self._save_wave(wave)
            self._retry_at = time.time() + RETRY_SECONDS
            return f"{len(failed)} ruine(s) à reprendre dans {RETRY_SECONDS // 60} min"
        return self._finish(wave)

    def _schedule_check(self) -> None:
        """Prochaine vérification des ruines : début de la fenêtre de la prochaine vague, ou dans N minutes."""
        st = self.store.state()
        self._next_check = next_check_at(self.store.get(), st["rules"], st["last_wave_at"], time.time())

    def _no_ruin(self, wave: dict) -> str:
        if wave["tries"] >= MAX_SCAN_TRIES:
            self.store.set_state(pending=None, wave=None)
            self._schedule_check()
            self.bot.log("Recyclage des ruines : aucune ruine trouvée après plusieurs recherches, vague abandonnée.", "warn", event=True)
            return "aucune ruine trouvée, vague abandonnée"
        self._retry_at = time.time() + RETRY_SECONDS
        return f"aucune ruine trouvée (essai {wave['tries']}/{MAX_SCAN_TRIES}), nouvelle recherche dans {RETRY_SECONDS // 60} min"

    def _finish(self, wave: dict) -> str:
        done = wave["done"]
        launched = [a for a, d in done.items() if d["status"] == "launched"]
        total = sum(done[a]["count"] for a in launched)
        sentence = f"{len(launched)} ruine(s) recyclée(s) ({total} recycleur(s)), {len(done) - len(launched)} non traitée(s)"
        self.store.set_state(pending=None, wave=None, last_wave={"at": wave["id"], "ruins": len(wave["found"]),
                                                                    "launched": len(launched), "recyclers": total})
        self.store.mark_handled(list(wave["found"]))
        self._schedule_check()  # la fenêtre de la prochaine vague repart de celle-ci
        for address, item in done.items():
            if item["status"] != "launched":
                self.bot.log(f"Recyclage des ruines : {address} non traitée ({item['why']}).", "warn", event=True, kind="failure")
        self.bot.log(f"Recyclage des ruines : {sentence}.", event=True, kind="launch")
        return sentence

    # ------------------------------------------------------------------ planètes, trajets, lancements
    def _planets(self) -> list[str]:
        names = [p["name"] for p in self.bot.supervisor.scanned_planets]
        return names or self.bot.supervisor.prefs.get()["catalog"]["planets"]

    async def _recycle_all(self, settings: dict, wave: dict, todo: list[str]) -> None:
        unit = UNITS[settings["unit"]]
        ceiling = (self.store.state()["rules"] or {}).get("ceiling")
        stocks, travel, info = await self._measure(unit, todo)
        want = {a: want_per_ruin(settings, info[a]["maximum"], ceiling) for a in todo}
        expire = {a: info[a]["expire_s"] for a in todo}
        plan, skipped = assign_planets(todo, stocks, travel, want, expire, settings["margin_s"])
        for address, why in skipped.items():
            wave["done"][address] = {"status": "skipped", "why": why}
        self._save_wave(wave)
        for planet in dict.fromkeys(p for p, _ in plan.values()):
            await self._launch_from(planet, unit, settings, wave, [a for a in plan if plan[a][0] == planet], plan, ceiling)

    async def _measure(self, unit: str, ruins: list[str]) -> tuple[dict, dict, dict]:
        """Recycleurs en stock par planète, trajet de chaque planète vers chaque ruine, et infobulle (expiration, maximum) de chaque
        ruine. Une planète sans recycleur n'est regardée qu'une fois ; une seule planète utile : un seul trajet par ruine."""
        stocks: dict[str, int] = {}
        travel: dict[tuple[str, str], int | None] = {}
        info: dict[str, dict] = {}
        for planet in self._planets():
            await self._probe(planet, unit, ruins[0], stocks, travel, info)
        usable = [p for p, n in stocks.items() if n > 0]
        for address in ruins:
            info.setdefault(address, {"expire_s": None, "maximum": None})
        if len(usable) > 1:
            for planet in usable:
                await self._measure_planet(planet, unit, ruins[1:], travel, info)
        return stocks, travel, info

    async def _probe(self, planet: str, unit: str, address: str, stocks: dict, travel: dict, info: dict) -> int | None:
        """Stock de recycleurs de la planète et son trajet vers la première ruine ; None : planète illisible, ignorée."""
        try:
            await self._select_planet(planet)
            dialog = await self._open(address, info)
            stocks[planet] = self.stock_of(dialog, unit)
            if stocks[planet] > 0:
                travel[(planet, address)] = await self._travel_with(unit, stocks[planet], info[address])
            await self.close_dialog()
        except GameUiError as exc:
            await self._abandon()
            self.bot.log(f"Recyclage des ruines : planète « {planet} » ignorée ({exc}).", "warn", event=True, kind="failure")
            return None
        return stocks[planet]

    async def _measure_planet(self, planet: str, unit: str, ruins: list[str], travel: dict, info: dict) -> None:
        try:
            await self._select_planet(planet)
            for address in ruins:
                dialog = await self._open(address, info)
                travel[(planet, address)] = await self._travel_with(unit, self.stock_of(dialog, unit), info[address])
                await self.close_dialog()
        except GameUiError as exc:
            await self._abandon()
            self.bot.log(f"Recyclage des ruines : trajets depuis « {planet} » incomplets ({exc}).", "warn", event=True, kind="failure")

    async def _open(self, address: str, info: dict) -> dict:
        """Recentre la carte sur la ruine, lit son infobulle (une fois par ruine) et ouvre la fenêtre de mission."""
        await self.search_ruin(address)
        if address not in info:
            info[address] = await self.read_ruin_info()
        return await self.open_debris_dialog(address)

    async def _travel_with(self, unit: str, stock: int, ruin: dict) -> int | None:
        """Trajet affiché avec une petite quantité de recycleurs (la durée ne dépend pas du nombre voulu)."""
        await self.set_quantity(unit, min(stock, ruin["maximum"] or stock))
        return self.travel_of(await self.read_dialog())

    async def _launch_from(self, planet: str, unit: str, settings: dict, wave: dict, ruins: list[str], plan: dict, ceiling) -> None:
        try:
            await self._select_planet(planet)
        except GameUiError as exc:
            for address in ruins:
                wave["done"][address] = {"status": "failed", "why": f"planète « {planet} » : {exc}"}
            self._save_wave(wave)
            return
        for address in ruins:
            wave["done"][address] = await self._launch_one(planet, unit, settings, address, plan[address][1], ceiling)
            self._save_wave(wave)

    async def _launch_one(self, planet: str, unit: str, settings: dict, address: str, quantity: int, ceiling) -> dict:
        info: dict = {}
        try:
            dialog = await self._open(address, info)
            stock = self.stock_of(dialog, unit)
            quantity = min(quantity, stock)
            if quantity < 1:
                await self.close_dialog()
                return {"status": "failed", "why": "plus de recycleurs sur la planète"}
            use_max = settings["mode"] == "max" and quantity >= stock
            value = await self.set_quantity(unit, None if use_max else quantity)
            quantity = await self._cap_value(unit, value, info[address]["maximum"], ceiling)
            travel = self.travel_of(await self.read_dialog())
            if arrives_in_time(travel, info[address]["expire_s"], settings["margin_s"]) is False:
                await self.close_dialog()
                return {"status": "skipped", "why": f"depuis {planet}, trajet {travel} s + marge {settings['margin_s']} s, expiration dans {info[address]['expire_s']} s"}
            outcome = await self.launch_fleet()
        except GameUiError as exc:
            await self._abandon()
            return {"status": "failed", "why": str(exc)}
        if outcome != "launched":
            await self._abandon()
            return {"status": "failed", "why": f"{planet}, {quantity} × {unit} — {outcome}"}
        self.bot.log(f"Recyclage lancé : {quantity} × {unit} de « {planet} » vers la ruine {address}.", event=True, kind="launch")
        return {"status": "launched", "planet": planet, "count": quantity, "unit": unit, "at": time.time(), "travel_s": travel}

    async def _abandon(self) -> None:
        """Après un échec : ferme la fenêtre de mission restée ouverte (sans elle, la recherche suivante serait bloquée)."""
        try:
            await self.close_dialog()
        except GameUiError:
            pass

    async def _cap_value(self, unit: str, value: int | None, maximum: int | None, ceiling: int | None) -> int:
        """Quantité réellement saisie ; si le bouton « Max » a dépassé le maximum de la ruine ou le plafond, elle est ramenée."""
        if value is None:
            raise GameUiError("quantité de recycleurs illisible")
        limit = min(v for v in (maximum, ceiling, value) if v)
        if value > limit:
            value = await self.set_quantity(unit, limit) or limit
        return value

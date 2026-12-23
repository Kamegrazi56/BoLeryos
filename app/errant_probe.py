"""Sondage automatique des Errants classés (GRAZI-166) : à la demande, jamais en boucle, le bot reprend la liste « Par planète » du scan des
Errants pour la planète de départ choisie, envoie un Drone (Pilier) ou une Sonde sur chaque planète d'Errant dans l'ordre du classement,
lit le rapport et note l'Errant. Les rapports ne sont jamais supprimés dans le jeu.

Relevé sur le vrai jeu (Asterion, 2026-12-06) :
  - recherche d'une adresse dans « Coordonnées ou pseudo » puis clic sur le résultat : la liste « Ensemble » met la planète en première
    ligne (`.continuous-inspector__list-row`, « Nom [AI] », « Planète · Adresse ») avec les boutons Flotte, Piliers, Sonde, Drone ;
  - Drone : la fenêtre « Rapport de drone » s'ouvre tout de suite ; Sonde : la flotte part sans fenêtre (« Capteurs » compte un vol), le
    rapport arrive dans la Messagerie, onglet « Espionnage » (voir probe_reports.py) ; un bouton grisé = hors du ratio ×2 de points.
Un lancement met le bot sur OFF : les autres fonctionnalités restent arrêtées jusqu'à ce que l'utilisateur les relance.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from uuid import uuid4

from . import human
from .planets import GameUiError, Interrupted
from .planning import TIMEZONE
from .probe_capacity import LABELS as UNIT_LABELS
from .probe_capacity import ProbeCapacity, room_for_batch
from .probe_reports import (INBOX_JS, MAIL_BUTTON, MAIL_TAB, MARK_MAIL_CLOSE_JS, MARK_MORE_JS, MARK_ROW_JS, READER_JS,
                            fresh_rows, is_new, parse_full_time, read_resources, subject_planet)
from .probe_store import (CLOSED, DONE, ENCRYPTED, METHODS, OUT_OF_RANGE, REFUSED, ProbeStore, exceeds, idle_session, pick_targets,
                          wanted_faction)
from .ruin_pages import MARK as RUIN_MARK
from .ruin_pages import RuinPages
from .spy import CLOSED_RE, read_amount
from .spy_clicks import (CLICK_ACK_SECONDS, CLICK_RETRIES, CLICK_RETRY_PAUSE, COUNT_ACCEPTED_JS, COUNT_MESSAGES_JS, DIALOG_OPEN_JS, LEAVES_JS,
                        FUEL_WARNING_JS, OUTCOME_JS, REPORT_JS, SpyClicks)
from .spying import RESOURCES
from .step_clock import StepClock, lap

BATCH_SIZE = 10  # Sondes lancées avant d'aller lire leurs rapports (la Messagerie n'est ouverte qu'une fois par lot)
FINAL_WAIT_SECONDS = 60.0  # une seule attente par séance, après le dernier lot
POLL_SECONDS = 5
ROW_WAIT_SECONDS = 6.0
ACK_SECONDS = 2.5  # un refus du jeu (« Impossible … ») apparaît en moins de 2 s
MAIL_WAIT_SECONDS = 6.0
REFUSAL_LIMIT = 3  # refus de suite (autres que les piliers fermés) : le jeu n'a plus de drones ou de sondes, on s'arrête
MISS_LIMIT = 3  # recherches de suite sans résultat
SILENT_LIMIT = 3  # GRAZI-211 : planètes de suite dont le clic sur Drone reste sans réponse (même après reprises) : le jeu ne répond plus, on s'arrête
MARK = "data-bot-probe"
LABELS = {"pilier": "Drone", "sonde": "Sonde"}

# Bouton d'action de la ligne de la planète : « missing » (ligne absente), « disabled » (grisé : hors du ratio ×2) ou « ok » (marqué).
ROW_BUTTON_JS = r"""([address, label, attribute]) => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const row of document.querySelectorAll('.continuous-inspector__list-row')) {
    if (!row.getClientRects().length) continue;
    const t = text(row);
    if (!/\[AI\]/.test(t) || !t.includes('· ' + address)) continue;
    const b = row.querySelector('button[aria-label="' + label + '"]');
    if (!b) return 'missing';
    if (b.disabled || b.getAttribute('aria-disabled') === 'true') return 'disabled';
    b.setAttribute(attribute, '1');
    return 'ok';
  }
  return 'missing';
}"""
MAIL_OPEN_JS = "() => [...document.querySelectorAll('.message-banner-title')].some((h) => h.getClientRects().length > 0)"
CLEAR_JS = "(attribute) => document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute))"


def _now() -> datetime:
    return datetime.now(TIMEZONE)


def _clock() -> str:
    return _now().strftime("%H:%M:%S")


def idle_status() -> dict:
    return {**idle_session(), "running": False, "sent": 0, "reuse": False}


class ProbeCampaign(ProbeCapacity, SpyClicks, RuinPages):
    """Un Drone ou une Sonde sur chaque planète d'Errant du classement de la planète de départ, jusqu'au nombre demandé."""

    feature_id = "errant_probe"
    _silent = 0  # planètes de suite sans aucune réponse du jeu au clic sur Drone
    _silence = ""  # ce que l'écran montrait au dernier clic resté sans réponse (phrase de journal)
    _leaves_before: list[str] | None = None  # textes visibles avant le clic : base de comparaison du diagnostic
    # GRAZI-211 : garde-fou de stock. `_stock` = effectif de Drones (ou de Sondes) lu sur la planète de départ, None : illisible ou pas encore lu.
    _stock: int | None = None
    _used = 0  # Drones ou Sondes lancés pendant la séance
    _room: int | None = None  # places de mission libres lues (Sondes seulement)
    _batch_cap = BATCH_SIZE  # Sondes à lancer avant de lire leurs rapports (borné par les places libres)
    _end_note = ""  # raison de l'arrêt des envois (stock ou carburant)
    fast_clicks = True  # GRAZI-176 : le sondage clique plus vite (moins de pas de souris, pas de défilement inutile)

    def __init__(self, bot, store: ProbeStore) -> None:
        super().__init__(bot)
        self.store = store
        self._status = idle_status()
        self._task: asyncio.Task | None = None
        self._cancel = False
        self._refusals = 0
        self._misses = 0
        self._batch: list[tuple[dict, datetime]] = []  # (planète d'Errant, heure du lancement) : Sondes en vol
        self._seen: set[str] = set()  # identifiants des rapports déjà lus pendant la séance

    # ------------------------------------------------------------------ commandes
    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> dict:
        return dict(self._status)

    def entries(self, planet: str) -> list[dict]:
        """Planètes d'Errants rangées sous cette planète du joueur dans le scan, dans l'ordre du classement."""
        groups = self.bot.errants.groups(self.bot.supervisor.scanned_planets)["planets"]
        return next((g["entries"] for g in groups if g["planet"] == planet), [])

    def start(self, reuse: bool = False) -> str | None:
        """Lance la séance en tâche de fond ; renvoie la raison du refus, ou None. Le bot passe sur OFF."""
        if self.running:
            return "un sondage est déjà en cours"
        settings = self.store.settings()
        refused = self._refusal(settings, reuse)
        if refused:
            return refused
        reason = self.bot.supervisor.game_blocker()
        if reason:
            return reason
        self.bot.scheduler.stop()  # les autres automatismes restent arrêtés jusqu'à ce que l'utilisateur les relance
        self._cancel, self._refusals, self._misses, self._batch, self._seen = False, 0, 0, [], set()
        self._silent, self._silence = 0, ""
        self._stock, self._used, self._room, self._batch_cap, self._end_note = None, 0, None, BATCH_SIZE, ""
        self._status = {**idle_status(), "running": True, "session_id": uuid4().hex, "started": _clock(), "planet": settings["planet"],
                        "method": settings["method"], "count": settings["count"], "reuse": reuse,
                        "message": "en attente de la fin du passage en cours"}
        self._task = asyncio.create_task(self._run(settings, reuse))
        return None

    def _refusal(self, settings: dict, reuse: bool) -> str | None:
        if not settings["planet"]:
            return "choisissez d'abord la planète de départ"
        if not any(v > 0 for v in settings["minimums"].values()):
            return "réglez au moins un minimum (Fer, Cristal ou Éther) : sinon aucun Errant ne serait retenu"
        entries = self.entries(settings["planet"])
        if not entries:
            return "aucun Errant classé pour cette planète : lancez d'abord un scan des Errants (avec le calibrage)"
        if not self._targets(settings, reuse):
            if not any(wanted_faction(e, settings["factions"]) for e in entries):
                return "aucun Errant classé sous cette planète n'est d'une faction cochée"
            return (f"toutes les cibles de cette planète ont été sondées depuis moins de {settings['delay_hours']} h "
                    "(cochez « Reprendre aussi les cibles déjà sondées » pour les refaire)")
        return None

    def _targets(self, settings: dict, reuse: bool) -> list[dict]:
        return pick_targets(self.entries(settings["planet"]), self.store.records(), settings["method"], settings["delay_hours"], _now(), reuse,
                            settings["factions"], settings["nearest_first"])

    def stop(self) -> None:
        if self.running:
            self._cancel = True
            self._status["message"] = "arrêt demandé"

    async def shutdown(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _guard(self) -> None:
        if self._cancel:
            raise Interrupted("arrêté par l'utilisateur")
        await super()._guard()

    # ------------------------------------------------------------------ séance
    async def _run(self, settings: dict, reuse: bool) -> None:
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                await self.bot.claim_bonus()
                self.bot.log(f"Sondage des Errants : séance lancée autour de {settings['planet']} ({METHODS[settings['method']]}, "
                             f"{settings['count']} cible(s), bot sur OFF).", event=True)
                await self._session(settings, self._targets(settings, reuse))
                self._status["message"] = self._end_note or "terminé"
        except Interrupted as exc:
            self._status["message"] = f"interrompu ({exc})"
        except GameUiError as exc:
            self._status["message"] = f"arrêté ({exc})"
            self.bot.log(f"Sondage des Errants : {exc}.", "warn", event=True)
        except Exception as exc:  # noqa: BLE001 — une erreur imprévue ne doit pas laisser l'état « en cours »
            self._status["message"] = f"erreur ({type(exc).__name__})"
            self.bot.log(f"Sondage des Errants : erreur imprévue ({type(exc).__name__}).", "error", event=True)
        finally:
            if self._end_note and not self._status["message"].startswith(self._end_note):
                self._status["message"] = f"{self._end_note} — {self._status['message']}"
            self._finish()

    def _finish(self) -> None:
        s = self._status
        s["running"], s["finished"] = False, _clock()
        self.store.add_session({k: s[k] for k in idle_session()} | {"day": _now().strftime("%d/%m/%Y"), "session_id": s["session_id"]})
        self.bot.log(f"Sondage des Errants : {s['message']} — {s['probed']} planète(s) sondée(s), {s['over']} au-dessus d'un minimum, "
                     f"{s['skipped']} écartée(s), {s['errors']} erreur(s).", event=True)

    async def _session(self, settings: dict, targets: list[dict]) -> None:
        await self._open_start(settings["planet"])
        await self._check_capacity(settings)
        self._status["message"] = "sondage en cours"
        pending: list[tuple[dict, datetime]] = []
        for target in targets:
            if self._status["sent"] >= settings["count"]:
                break
            if len(self._batch) >= self._batch_cap:
                pending.extend(self._batch)
                self._batch.clear()
                pending = await self._read_mail(pending, settings)
                if pending:
                    self.bot.log(f"Sondage des Errants : {len(pending)} rapport(s) en attente, nouvelle lecture au prochain lot.")
                await self._refresh_capacity(settings)
            if self._stock is not None and self._used >= self._stock:
                label = UNIT_LABELS[settings["method"]]
                self._end_note = f"terminé : plus de {label} sur {settings['planet']} ({self._used} lancé(s))"
                self.bot.log(f"Sondage des Errants : {self._end_note}.", "warn", event=True)
                break
            await self._guard()
            sent_before = self._status["sent"]
            await self._one(target, settings)
            if self._end_note:
                break
            await human.think(self.settings)
            if self._status["sent"] > sent_before and await self._late_fuel_warning():
                break
        pending.extend(self._batch)
        self._batch.clear()
        await self._collect(pending, settings)

    async def _late_fuel_warning(self) -> bool:
        """Un refus tardif peut encore être affiché entre deux cibles ou juste avant la lecture des rapports."""
        if not self._batch:
            return False
        warning = await self.page.evaluate(FUEL_WARNING_JS)
        if not warning:
            return False
        target, _ = self._batch.pop()
        self._used -= 1
        self._status["sent"] -= 1
        self._refused(target, "sonde", warning)
        return True

    async def _check_capacity(self, settings: dict) -> None:
        """GRAZI-211 : lit le stock de Drones (ou de Sondes) de la planète de départ avant le premier lancement. Illisible : aucune limite."""
        planet, method = settings["planet"], settings["method"]
        label = UNIT_LABELS[method]
        try:
            seen = await self._read_capacity(planet, method)
        except GameUiError as exc:
            seen = {"stock": None, "room": None}
            self.bot.log(f"Sondage des Errants : stock de {label} illisible sur {planet} ({exc}) ; séance sans limite de stock.", "warn", event=True)
        else:
            if seen["stock"] is None:
                self.bot.log(f"Sondage des Errants : ligne « {label} » introuvable sur Opérations › Piliers ; séance sans limite de stock.", "warn", event=True)
        if seen["stock"] == 0:
            raise GameUiError(f"aucun {label} sur {planet} (stock lu : 0)")
        if method == "sonde" and seen["room"] == 0:
            seen = await self._wait_for_room(planet, method)
        self._apply_capacity(seen, settings)
        await self._open_start(planet)  # retour sur la Galaxie, planète de départ active

    def _apply_capacity(self, seen: dict, settings: dict) -> None:
        label = UNIT_LABELS[settings["method"]]
        if seen["stock"] is not None:
            self._stock = self._used + seen["stock"]
            if seen["stock"] < settings["count"]:
                self.bot.log(f"Sondage des Errants : {seen['stock']} {label}(s) en stock sur {settings['planet']} : la séance s'arrêtera "
                             f"après {seen['stock']} lancement(s).", event=True)
        self._room = seen["room"]
        if settings["method"] == "sonde":
            self._batch_cap = max(1, room_for_batch(seen["room"], BATCH_SIZE))

    async def _refresh_capacity(self, settings: dict) -> None:
        """Après un lot de Sondes : relit le stock et les places (les Sondes revenues libèrent leur place) ; rien à faire pour les Drones."""
        if settings["method"] != "sonde":
            return
        planet = settings["planet"]
        try:
            seen = await self._read_capacity(planet, "sonde")
            if seen["room"] == 0:
                seen = await self._wait_for_room(planet, "sonde")
        except GameUiError as exc:
            if "place de mission" in str(exc):
                raise
            seen = {"stock": None, "room": None}  # relecture impossible : on garde les limites connues
            self.bot.log(f"Sondage des Errants : relecture du stock de Sondes impossible ({exc}).", "warn", event=True)
        self._apply_capacity(seen, settings)
        await self._open_start(planet)

    async def _stock_note(self, settings: dict) -> str:
        """Phrase pour le message d'arrêt « le jeu ne répond plus » : le stock de Drones relu à cet instant (vide si illisible)."""
        try:
            seen = await self._read_capacity(settings["planet"], settings["method"])
        except Exception:  # noqa: BLE001 - diagnostic facultatif : il ne doit pas masquer la raison de l'arrêt
            return ""
        label = UNIT_LABELS[settings["method"]]
        return "" if seen["stock"] is None else f" ; stock de {label} relu sur {settings['planet']} : {seen['stock']}"

    async def _open_start(self, planet: str) -> None:
        """Galaxie ouverte et planète de départ active : c'est d'elle que partent les Drones et les Sondes."""
        await self._ensure_galaxy()
        await self._select_planet(planet)
        await self._settle(planet)
        await self._remember(planet)

    # ------------------------------------------------------------------ une planète d'Errant
    async def _one(self, target: dict, settings: dict) -> None:
        method = settings["method"]
        clock = StepClock()
        await self._messages_gone()  # un message du jeu encore affiché peut masquer la recherche, et un identique ne serait pas répété
        lap(clock, "message précédent")
        try:
            await self.search_ruin(target["address"], submit=False, clock=clock, fast=True)  # sans Entrée : voir RuinPages.search_ruin
        except GameUiError as exc:
            self._miss(target, str(exc))
            return
        self._misses = 0
        state = await self._wait_row(target["address"], LABELS[method])
        lap(clock, "ligne de la planète")
        if state != "ok":
            self._unusable(target, method, state)
            return
        before = await self.page.evaluate(COUNT_MESSAGES_JS)
        if before and await self._late_fuel_warning():
            return
        accepted_before = await self.page.evaluate(COUNT_ACCEPTED_JS)
        self._leaves_before = await self.page.evaluate(LEAVES_JS) if method == "pilier" else None
        launched = _now()  # avant le clic : le jeu date le rapport à la minute, une heure prise après l'attente serait trop tardive
        await self._press_marked()
        lap(clock, f"clic {LABELS[method]}")
        if method == "pilier":
            await self._after_drone(target, settings, (before, accepted_before), clock)
        else:
            await self._after_sonde(target, before, launched)
        self.bot.log(f"Sondage des Errants : durées de {target['address']} — {clock.summary()}.")

    def _miss(self, target: dict, why: str) -> None:
        self._misses += 1
        self._status["errors"] += 1
        self.bot.log(f"Sondage des Errants : {target['name']} ({target['address']}) — {why}.", "warn", event=True)
        if self._misses >= MISS_LIMIT:
            raise GameUiError(f"{MISS_LIMIT} recherches de suite sans résultat")

    def _unusable(self, target: dict, method: str, state: str) -> None:
        if state == "disabled":  # grisé : hors du ratio ×2 de points ; inutile de redemander à la prochaine séance
            self._status["skipped"] += 1
            self.store.record(target["address"], target, OUT_OF_RANGE, method)
            return
        self._status["errors"] += 1
        self.bot.log(f"Sondage des Errants : {target['name']} ({target['address']}) — ligne ou bouton « {LABELS[method]} » introuvable.",
                     "warn", event=True)

    async def _wait_row(self, address: str, label: str) -> str:
        """Attend la ligne de la planète dans « Ensemble » ; marque son bouton. Renvoie « ok », « disabled » ou « missing »."""
        await self._show_overview()
        end = time.monotonic() + ROW_WAIT_SECONDS
        while True:
            state = await self.page.evaluate(ROW_BUTTON_JS, [address, label, MARK])
            if state != "missing" or time.monotonic() >= end:
                return state
            await asyncio.sleep(0.3)

    async def _show_overview(self) -> None:
        tab = self.page.get_by_role("tab", name="Ensemble", exact=True)
        if await tab.count() and await tab.first.get_attribute("aria-selected") != "true":
            await self._guard()
            await human.click(self.page, tab.first, self.settings, fast=True)

    # ------------------------------------------------------------------ réponse du jeu
    async def _press_marked(self) -> None:
        """Clique le bouton marqué par `_wait_row`, puis retire la marque."""
        try:
            await self._guard()
            await human.click(self.page, self.page.locator(f"[{MARK}]").first, self.settings, fast=True)
        finally:
            await self.page.evaluate(CLEAR_JS, MARK)

    async def _answer(self, target: dict, counts: tuple[int, int]) -> dict | None:
        """Réponse du jeu au clic sur Drone : « report », « refused », ou « sent » (bandeau vu, rapport pas ouvert) ; None si rien.

        GRAZI-203 : le jeu ignore parfois le clic, sans rien afficher, tant que la carte se recharge après la recherche (relevé Kael :
        1er clic ignoré, 2e accepté 8 s plus tard). Sans bandeau, rapport ni refus au bout de CLICK_ACK_SECONDS, on reclique ; un clic dont
        le bandeau vert est apparu n'est jamais refait (le Drone est parti)."""
        seen = None
        for retry in range(CLICK_RETRIES + 1):
            seen = await self._watch(*counts, CLICK_ACK_SECONDS)
            if seen or retry == CLICK_RETRIES:
                break
            self._silence = await self._silence_note(target["address"], LABELS["pilier"], self._leaves_before)
            self.bot.log(f"Sondage des Errants : clic sur {LABELS['pilier']} ignoré par le jeu pour {target['name']} ({target['address']}), "
                         f"nouvel essai ({retry + 1}/{CLICK_RETRIES}){self._silence}.", "warn", event=True)
            await asyncio.sleep(CLICK_RETRY_PAUSE)
            if await self._wait_row(target["address"], LABELS["pilier"]) != "ok":
                return None
            await self._press_marked()
        if seen is None or seen["kind"] != "accepted":
            return seen
        return await self._outcome(counts[0]) or {"kind": "sent"}

    async def _after_drone(self, target: dict, settings: dict, counts: tuple[int, int], clock: StepClock) -> None:
        outcome = await self._answer(target, counts)
        lap(clock, "réponse du jeu")
        if outcome is None:
            self._status["errors"] += 1
            self.bot.log(f"Sondage des Errants : aucune réponse du jeu pour {target['name']} ({target['address']}), même après "
                         f"{CLICK_RETRIES} nouvel(s) essai(s){self._silence}.", "warn", event=True)
            self._silent += 1
            if self._silent >= SILENT_LIMIT:
                raise GameUiError(f"le jeu ne répond plus aux clics sur {LABELS['pilier']} ({SILENT_LIMIT} planètes de suite sans réponse"
                                  f"{await self._stock_note(settings)})")
        elif outcome["kind"] == "sent":
            self._silent, self._used = 0, self._used + 1
            self._status["errors"] += 1
            self.bot.log(f"Sondage des Errants : Drone parti vers {target['name']} ({target['address']}) mais son rapport ne s'est pas ouvert ; "
                         "il est peut-être dans la Messagerie.", "warn", event=True)
        elif outcome["kind"] == "refused":  # refus du jeu : aucun Drone parti
            self._silent = 0
            self._refused(target, settings["method"], outcome["text"])
        else:
            self._refusals = self._silent = 0
            self._used += 1  # le Drone est parti, son rapport est ouvert
            await self._read_drone(target, settings, clock)

    async def _after_sonde(self, target: dict, before: int, launched: datetime) -> None:
        end = time.monotonic() + ACK_SECONDS
        while time.monotonic() < end:
            outcome = await self.page.evaluate(OUTCOME_JS, before)
            if outcome and outcome["kind"] == "refused":
                self._refused(target, "sonde", outcome["text"])
                return
            await asyncio.sleep(0.2)
        if await self.page.evaluate(DIALOG_OPEN_JS):  # une fenêtre de rapport inattendue masquerait la liste
            await self._close_report("Fermer le message")
        self._refusals = 0
        self._used += 1
        self._status["sent"] += 1
        self._batch.append((target, launched))

    def _refused(self, target: dict, method: str, text: str) -> None:
        if "carburant insuffisant" in text.casefold():
            # Le manque de carburant concerne le départ. La cible reste disponible après ravitaillement.
            self._end_note = "arrêté (carburant insuffisant)"
            self._status["message"] = self._end_note
            self.bot.log(f"Sondage des Errants : {self._end_note} avant l'envoi vers {target['address']}.", "warn", event=True)
            return
        if CLOSED_RE.search(text):
            self._refusals = 0
            self._status["skipped"] += 1
            self.store.record(target["address"], target, CLOSED, method)
            return
        self._refusals += 1
        self._status["errors"] += 1
        self.store.record(target["address"], target, REFUSED, method)
        self.bot.log(f"Sondage des Errants : {target['name']} ({target['address']}) refusé : « {text} ».", "warn", event=True)
        if self._refusals >= REFUSAL_LIMIT:
            raise Interrupted(f"{REFUSAL_LIMIT} refus de suite (dernier message : « {text} »)")

    async def _read_drone(self, target: dict, settings: dict, clock: StepClock) -> None:
        raw = await self.page.evaluate(REPORT_JS, list(RESOURCES)) or {}
        amounts = {r: read_amount(raw.get(r)) for r in RESOURCES}
        lap(clock, "lecture du rapport")
        await self._close_report("Fermer le message", clock)  # le rapport n'est jamais supprimé
        if any(v is None for v in amounts.values()):
            if raw.get("noAccess"):
                self._encrypted(target, settings["method"])  # le moyen du réglage (« pilier »), pas « drone » : sinon la planète n'est pas reconnue comme déjà tentée
                return
            self._status["errors"] += 1
            self.bot.log(f"Sondage des Errants : rapport de {target['name']} ({target['address']}) illisible, planète à retenter.", "warn", event=True)
            return
        self._status["sent"] += 1
        self._keep(target, settings, {r: int(v) for r, v in amounts.items()}, "drone", "")

    def _encrypted(self, target: dict, method: str) -> None:
        """GRAZI-203 : rapport sans aucune ressource (« Accès : 0/6 », tout « Données cryptées ») : la technologie d'espionnage ne suffit pas
        contre cet Errant. Ce n'est pas une erreur : la planète est écartée et, comme un refus du jeu, pas retentée pendant le délai
        (un nouveau Drone coûterait des RT pour le même résultat)."""
        self._status["skipped"] += 1
        self.store.record(target["address"], target, ENCRYPTED, method)
        self.bot.log(f"Sondage des Errants : {target['name']} ({target['address']}) — rapport chiffré (accès 0/6), planète écartée.", event=True)

    def _keep(self, target: dict, settings: dict, resources: dict, method: str, report_at: str) -> None:
        over = exceeds(resources, settings["minimums"])
        self.store.record(target["address"], target, DONE, method, resources, over, report_at, self._status.get("session_id", ""))
        self._status["probed"] += 1
        self._status["over"] += int(over)
        if over:
            details = ", ".join(f"{r} {resources[r]:,}".replace(",", " ") for r in RESOURCES)
            self.bot.log(f"Sondage des Errants : {target['name']} ({target['address']}) retenu — {details}.", event=True, kind="launch")

    # ------------------------------------------------------------------ rapports de sonde (Messagerie)
    async def _collect(self, pending: list[tuple[dict, datetime]], settings: dict) -> None:
        """Dernière chance pour tous les rapports, y compris ceux des lots précédents."""
        history = True
        end = time.monotonic() + FINAL_WAIT_SECONDS
        while pending:
            prefix = f"{self._end_note} — " if self._end_note else ""
            self._status["message"] = f"{prefix}attente de {len(pending)} rapport(s) de sonde"
            pending = await self._read_mail(pending, settings, history=history)
            history = False
            if not pending or time.monotonic() >= end:
                break
            for _ in range(POLL_SECONDS):
                await self._guard()
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(1, remaining))
        for target, _launched in pending:
            self._status["errors"] += 1
            self.bot.log(f"Sondage des Errants : pas de rapport reçu de {target['name']} ({target['address']}) à temps.", "warn", event=True)
        self._status["message"] = "sondage en cours"

    async def _recent_rows(self, rows: list[dict], pending: list[tuple[dict, datetime]]) -> list[dict]:
        """Remonte une seule fois aux premiers envois encore sans rapport, sans parcourir les anciennes séances."""
        earliest = min(launched for _, launched in pending)
        initial = len(rows)
        launches = {target["address"]: launched for target, launched in pending}
        for _ in range(150):  # garde-fou pour 2 000 cibles et des pages de 15 messages
            now = _now()
            if not rows or not is_new(rows[-1], earliest, now):
                break
            found = {row["address"] for row in rows if row["address"] in launches and is_new(row, launches[row["address"]], now)}
            if len(found) == len(launches):
                break
            await self._guard()
            if not await self._mark_click(MARK_MORE_JS, RUIN_MARK):
                break
            end = time.monotonic() + MAIL_WAIT_SECONDS
            while time.monotonic() < end:
                await self._guard()
                await asyncio.sleep(0.2)
                updated = await self.page.evaluate(INBOX_JS)
                if len(updated) > len(rows):
                    rows = updated
                    break
            else:
                self.bot.log("Sondage des Errants : la liste des rapports ne s’allonge plus.")
                break
        self.bot.log(f"Sondage des Errants : contrôle final de {len(pending)} envoi(s), "
                     f"{len(rows)} messages consultés dont {len(rows) - initial} supplémentaires.")
        return rows

    async def _read_mail(self, pending: list[tuple[dict, datetime]], settings: dict, *, history: bool = False) -> list[tuple[dict, datetime]]:
        await self._open_mail()
        try:
            rows = await self.page.evaluate(INBOX_JS)
            if history:
                rows = await self._recent_rows(rows, pending)
            left = []
            for target, launched in pending:
                if not await self._take(target, launched, rows, settings):
                    left.append((target, launched))
            return left
        finally:
            await self._close_mail()

    async def _wait_report(self, planet: str) -> dict | None:
        """Le lecteur peut encore afficher le rapport précédent pendant le chargement."""
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            await self._guard()
            await asyncio.sleep(0.2)
            report = await self.page.evaluate(READER_JS)
            if not report or subject_planet(report["subject"]) != planet:
                continue
            if not report["report"] or report["report"] in self._seen:
                continue
            if report.get("noAccess") or len(report["lines"]) >= 3:
                return report
        return None

    async def _take(self, target: dict, launched: datetime, rows: list[dict], settings: dict) -> bool:
        for index in fresh_rows(rows, target["address"], launched, _now()):
            await self._guard()
            if not await self._mark_click(MARK_ROW_JS, [rows[index], RUIN_MARK]):  # la marque de RuinPages : c'est elle que `_mark_click` clique
                continue
            report = await self._wait_report(target["planet"])
            if not report:
                continue
            resources = read_resources(report["lines"], read_amount)
            self._seen.add(report["report"])
            if resources is None and report.get("noAccess"):
                self._encrypted(target, "sonde")
            elif resources is None:
                self._status["errors"] += 1
                self.bot.log(f"Sondage des Errants : rapport de {target['name']} illisible, planète à retenter.", "warn", event=True)
            else:
                self._keep(target, settings, resources, "sonde", report["date"] if parse_full_time(report["date"]) else "")
            return True
        return False

    async def _open_mail(self) -> None:
        page = self.page
        button = page.get_by_role("button", name=MAIL_BUTTON, exact=True)
        if not await button.count():
            raise GameUiError("bouton « Messagerie » introuvable")
        await self._guard()
        await human.click(page, button.first, self.settings, fast=True)
        end = time.monotonic() + MAIL_WAIT_SECONDS
        while time.monotonic() < end and not await page.evaluate(MAIL_OPEN_JS):
            await asyncio.sleep(0.25)
        if not await page.evaluate(MAIL_OPEN_JS):
            raise GameUiError("la Messagerie ne s'ouvre pas")
        tab = page.get_by_role("tab", name=MAIL_TAB, exact=True)
        if await tab.count():
            await human.click(page, tab.first, self.settings, fast=True)
        await asyncio.sleep(1.0)  # la liste des rapports se charge après l'ouverture

    async def _close_mail(self) -> None:
        page = self.page
        if not await page.evaluate(MAIL_OPEN_JS):
            return
        if await page.evaluate(MARK_MAIL_CLOSE_JS, MARK):
            try:
                await human.click(page, page.locator(f"[{MARK}]").first, self.settings, fast=True)
            finally:
                await page.evaluate(CLEAR_JS, MARK)
        else:
            await page.keyboard.press("Escape")
        await asyncio.sleep(0.5)

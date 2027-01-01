"""Ordonnanceur : lance les fonctionnalités activées quand leur minuteur arrive à échéance.

- Interrupteur général (« Bot ON/OFF ») : à OFF, rien ne tourne ; au redémarrage du conteneur, chaque instance reprend
  l'état (ON ou OFF) de son dernier ordre (`restore`) ; une pause en cours compte comme OFF.
- Un seul passage à la fois (verrou `bot.work`, partagé avec le scan des planètes) : si plusieurs fonctionnalités sont à
  échéance, la plus haute dans la liste de priorités passe d'abord, les autres attendent leur tour.
- Un passage commencé va toujours jusqu'au bout (pas d'interruption en plein clic), y compris si le bot passe à OFF.
- Le minuteur redémarre à la FIN du passage : durée tirée au hasard entre minimum et maximum. Une pause de quelques
  secondes sépare deux passages consécutifs.
- Un passage n'a pas lieu (et reste dû) tant que le bot n'est pas dans une partie ou que le contrôle manuel est actif.
"""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Callable

from . import log_context
from .diagnostics import technical_error
from .bot_state import BotState
from .engine import describe_unsupported
from .fleets import when
from .features import Feature, FeaturesError, FeatureStore, IncompletePass
from .pause import BotPause

TICK_SECONDS = 1.0  # fréquence à laquelle l'ordonnanceur regarde si une fonctionnalité est due
SELF_TIMED_MIN_SECONDS = 60.0  # relance automatique : jamais deux passages à moins d'une minute
SELF_TIMED_FALLBACK_SECONDS = 30 * 60.0  # relance automatique : vérification de secours (Fouille lancée à la main…)
HYBRID_MIN_SECONDS = 10.0  # minuteur du jeu : jamais de passage à moins de 10 s de l'heure annoncée
HYBRID_JITTER_SECONDS = (15.0, 45.0)  # petit délai au hasard après l'heure annoncée (un humain n'agit pas à la seconde près)
HYBRID_SAFETY_SECONDS = 2 * 3600.0  # vérification de secours : même quand toutes les heures sont connues, un passage toutes les 2 h au plus tard
RECOVERY_WAIT_SECONDS = 2 * 60.0  # écran « Récupération interrompue » : attente avant de retenter le passage
RECOVERY_ATTEMPTS = 3  # au bout de 3 passages tombés sur cet écran, on passe à la fonctionnalité suivante


@dataclass
class _Runtime:
    next_at: float | None = None  # horloge monotone ; None : pas de passage prévu
    last_at: float | None = None  # heure réelle du dernier passage
    last_start: float | None = None
    last_result: str = ""
    last_ok: bool = True
    last_optimised: bool = False  # Le dernier passage peut précéder un changement de pilotage.
    running: bool = False


class Scheduler:
    def __init__(
        self,
        bot,
        store: FeatureStore,
        features: tuple[Feature, ...],
        *,
        blocker: Callable[[], str | None],
        gap: tuple[float, float] = (3.0, 8.0),
        tick: float = TICK_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
        recovery_wait: float = RECOVERY_WAIT_SECONDS,
        state: BotState | None = None,
    ) -> None:
        self._state = state
        self._recovery_wait = recovery_wait
        self.bot = bot
        self.store = store
        self._features = {f.id: f for f in features}
        self._blocker = blocker
        self._gap = gap
        self._tick = tick
        self.started_at: float | None = None
        self._clock = clock
        self._rng = rng or random.Random()
        self._runtime = {f.id: _Runtime() for f in features}
        self._on = False
        self._task: asyncio.Task | None = None
        self.waiting = ""  # pourquoi aucun passage n'a lieu alors qu'un est dû
        self.pause = BotPause(self)  # OFF pour une durée, puis ON tout seul

    # ------------------------------------------------------------------ interrupteur général
    @property
    def on(self) -> bool:
        return self._on

    def restore(self) -> bool:
        """Redémarrage du conteneur : remet le bot sur ON s'il y était au dernier ordre. Vrai si c'est fait."""
        if self._on or self._state is None or not self._state.was_on():
            return False
        self.bot.log("Redémarrage : le bot reprend sur ON, comme avant.", event=True)
        self.start()
        return True

    def start(self) -> None:
        self.pause.cancel()  # le dernier ordre l'emporte sur une pause en cours
        self._remember(True)
        if not self._on:
            self._on = True
            self.bot.log("Bot : ON.", event=True)
        for fid in self.store.order:  # une fonctionnalité activée sans passage prévu passe tout de suite
            rt = self._runtime[fid]
            if self._enabled(fid) and rt.next_at is None:
                rt.next_at = self._clock()
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        """OFF : le passage en cours se termine, puis plus rien ne tourne."""
        self.pause.cancel()
        self._remember(False)  # même déjà sur OFF : un vieil « ON » du fichier ne doit pas revenir au prochain démarrage
        if self._on:
            self._on = False
            self.waiting = ""
            self.bot.log("Bot : OFF (le passage en cours se termine).", event=True)

    def _remember(self, on: bool) -> None:
        if self._state is not None:
            self._state.remember(on)

    async def shutdown(self) -> None:
        """Arrêt de l'application ou de l'instance : n'écrit rien (l'ordre du joueur reste celui du fichier)."""
        self.pause.cancel()  # instance arrêtée : la pause ne doit pas la relancer
        self._on = False
        task, self._task = self._task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    # ------------------------------------------------------------------ réglages
    def _pilot(self, fid: str):
        control = getattr(self.bot, "optimisation", None)
        return control if control and control.manages(fid) else None

    def _enabled(self, fid: str) -> bool:
        pilot = self._pilot(fid)
        return pilot.active(fid) if pilot else self.store.get(fid)["enabled"]

    def change_pilot(self, fid: str) -> None:
        """Le créneau change de propriétaire, sans modifier les réglages de la liste."""
        rt = self._runtime[fid]
        rt.next_at = self._clock() if self._enabled(fid) else None
        self.bot.reset_failures(fid)

    def update(self, fid: str, patch: dict) -> dict:
        """Enregistre les réglages d'une fonctionnalité. Lève KeyError (inconnue) ou FeaturesError (refusé)."""
        before = self.store.get(fid)
        was = before["enabled"]
        if pilot := self._pilot(fid):
            if patch.get("enabled") is not True:
                return self.store.update(fid, patch)
            try:
                pilot.release(self.store, fid, patch)
            except OSError as exc:
                raise FeaturesError(["Impossible de rendre la main à la fonction séparée."]) from exc
            self.change_pilot(fid)
            self.bot.log(f"« {self._features[fid].label} » reprend sa liste séparée.", event=True)
            return self.store.get(fid)
        saved = self.store.update(fid, patch)
        if saved["ignore_planning"] != before["ignore_planning"]:
            etat = "travaille aussi hors planning" if saved["ignore_planning"] else "suit de nouveau le planning"
            self.bot.log(f"Fonctionnalité « {self._features[fid].label} » : {etat}.", event=True)
        rt = self._runtime[fid]
        label = self._features[fid].label
        if saved["enabled"] and not was:
            rt.next_at = self._clock()  # lancée tout de suite (dès que le bot est sur ON)
            reset = getattr(self.bot, "reset_failures", None)
            if reset is not None:
                reset(fid)  # réactivée après vérification : les échecs d'avant ne comptent plus
            self.bot.log(f"Fonctionnalité « {label} » activée.", event=True)
        elif was and not saved["enabled"]:
            rt.next_at = None
            self.bot.log(f"Fonctionnalité « {label} » désactivée.", event=True)
        return saved

    def wake(self, fid: str) -> None:
        """Fait passer la fonctionnalité au prochain tour, sans attendre son minuteur (ex. un retour de flotte vient d'être programmé).
        Sans effet si elle est éteinte, si le bot est sur OFF (le passage viendra à l'allumage) ou si elle tourne déjà."""
        rt = self._runtime.get(fid)
        if rt is not None and not rt.running and self._enabled(fid):
            rt.next_at = self._clock()

    def pending(self, fid: str) -> bool:
        """Un réveil supplémentaire ne ferait que répéter la demande en cours."""
        return self._runtime[fid].running or self._timer_in(fid, self._clock()) == 0

    def reorder(self, order: list[str]) -> list[str]:
        return self.store.set_order(order)

    # ------------------------------------------------------------------ passages
    def _paused(self, fid: str) -> str | None:
        """Horaires propres à la fonctionnalité (Piratage, Exploration) : raison si elle est hors de ses plages."""
        check = getattr(self.bot, "feature_pause", None)
        return check(fid) if check is not None else None

    def _save_due(self) -> bool:
        fleets = getattr(self.bot, "fleets", None)
        return "fleets" in self._features and fleets is not None and fleets.save_due()

    def _excavation_return_in(self) -> float | None:
        """Le retour est prioritaire sans écraser le minuteur ordinaire des Fouilles."""
        store = getattr(self.bot, "excavations", None)
        if store is None:
            return None
        now = time.time()
        due = store.event_return_at(now)
        if due is None:
            return None
        rt = self._runtime["excavations"]
        # Une erreur avant la lecture laisse l'ancienne échéance dans le fichier.
        if rt.last_at and rt.last_start and due <= rt.last_start:
            due = rt.last_at + SELF_TIMED_MIN_SECONDS
        return max(0.0, due - now)

    def excavation_return_due(self) -> bool:
        rt = self._runtime.get("excavations")
        if not rt or not self.store.get("excavations")["enabled"]:
            return False
        return rt.running or self._excavation_return_in() == 0

    def _timer_in(self, fid: str, now: float) -> float | None:
        """Même échéance pour le lancement, le compte à rebours et la prochaine activité."""
        rt = self._runtime[fid]
        if rt.next_at is None:
            return None
        if fid == "excavations" and not rt.running:
            remaining = self._excavation_return_in()
            if remaining is not None:
                return remaining
        return max(0.0, rt.next_at - now)

    def _order(self) -> list[str]:
        control = getattr(self.bot, "optimisation", None)
        return control.schedule(self.store.order) if control else self.store.order

    def _due(self) -> Feature | None:
        now = self._clock()
        # Une mission déjà partie conserve son rappel, même si les retours manuels sont désactivés.
        if self._save_due():
            return self._features["fleets"]
        order = self._order()
        for fid in sorted(order, key=lambda fid: not self._features[fid].urgent):
            if self._enabled(fid) and self._timer_in(fid, now) == 0 and not self._paused(fid):
                return self._features[fid]  # hors de ses horaires : reste due, et passe dès le début de sa plage
        return None

    def _draw_delay(self, fid: str) -> float:
        if pilot := self._pilot(fid):
            return pilot.policy.interval_minutes * 60.0
        entry = self.store.get(fid)
        return self._rng.uniform(entry["min_minutes"], entry["max_minutes"]) * 60.0

    async def step(self) -> bool:
        """Un tour d'ordonnanceur : lance au plus un passage. Retourne True si un passage a eu lieu."""
        if not self._on or self._due() is None:
            self.waiting = ""
            return False
        async with self.bot.work:  # un seul passage à la fois (partagé avec le scan des planètes)
            feature = self._due()  # revérifié : la liste a pu changer pendant l'attente du verrou
            if feature is None or not self._on:
                return False
            reason = self._blocker()
            if reason:
                if self.waiting != reason:
                    self.bot.log(f"« {feature.label} » en attente avant démarrage — {reason}", event=True, feature=feature.id)
                self.waiting = reason
                return False
            self.waiting = ""
            await self._run(feature)
        return True

    async def _attempt(self, feature: Feature) -> tuple[str, bool]:
        """Un essai du passage : bonus d'activité au début, puis la fonctionnalité."""
        step = "vérification du moteur"
        pilot = self._pilot(feature.id)
        try:
            engine = getattr(self.bot, "engine", None)
            if engine is not None and not engine.supports(feature.id):  # moteur de l'instance sans cette fonctionnalité
                return describe_unsupported(engine, feature.label), True
            claim = getattr(self.bot, "claim_bonus", None)
            if claim is not None and not (feature.id == "fleets" and self._save_due()):  # bonus d'activité récupéré au début de chaque action, quelle que soit la planète
                step = "récupération du bonus"
                await claim()
            if pilot is not self._pilot(feature.id):
                return "Mode de pilotage modifié pendant la préparation. Passage annulé.", True
            step = f"exécution de {feature.label}"
            return await feature.run(self.bot), True
        except IncompletePass as exc:
            return str(exc), False
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - une fonctionnalité en échec ne doit pas arrêter les autres
            return technical_error(exc, step), False

    async def _recovery_screen(self) -> bool:
        check = getattr(self.bot, "recovery_screen", None)
        return bool(check is not None and await check())

    async def _run(self, feature: Feature) -> None:
        """Passage d'une fonctionnalité. Si le jeu affiche « Récupération interrompue » à la fin, le bot attend 2 min,
        clique sur « Réessayer » et retente ; au bout de 3 essais tombés sur cet écran, il passe à la suite."""
        rt = self._runtime[feature.id]
        rt.last_start = self.started_at = time.time()
        rt.running = True
        try:
            for attempt in range(1, RECOVERY_ATTEMPTS + 1):
                optimised = self._pilot(feature.id) is not None
                with log_context.for_feature(feature.id) as failures:
                    result, ok = await self._attempt(feature)
                if not await self._recovery_screen():
                    break
                if attempt == RECOVERY_ATTEMPTS:
                    result, ok = f"abandonné : écran « Récupération interrompue » {RECOVERY_ATTEMPTS} fois de suite", False
                    self.bot.log(f"« {feature.label} » : écran « Récupération interrompue » au {attempt}e essai ; "
                                 "passage à la fonctionnalité suivante.", "error", event=True, kind="attention", feature=feature.id)
                    break
                self.bot.log(f"« {feature.label} » : écran « Récupération interrompue » du jeu (essai {attempt}/{RECOVERY_ATTEMPTS}) ; "
                             f"nouvel essai dans {int(self._recovery_wait // 60)} min.", "warn", event=True, feature=feature.id)
                await asyncio.sleep(self._recovery_wait)
                if not self._on:  # bot passé sur OFF pendant l'attente : on s'arrête là
                    result, ok = "arrêté : écran « Récupération interrompue », bot passé sur OFF", False
                    break
                retry = getattr(self.bot, "retry_recovery", None)
                if retry is not None:
                    await retry()
        finally:
            rt.running = False
            self.started_at = None
        rt.last_at, rt.last_result, rt.last_ok = time.time(), result, ok
        rt.last_optimised = optimised
        self.bot.log(f"Fonctionnalité « {feature.label} » : {result}.", "info" if ok else "error", event=True, feature=feature.id)
        if not ok:
            failures.insert(0, result)
        if failures and getattr(self.bot, "on_alert", None):
            # L'envoi ne doit pas retenir le verrou du jeu, même si Discord est lent.
            self.bot._spawn(self._notify_failure(feature, tuple(failures)))
        # Le minuteur repart de la FIN du passage (laisse des créneaux aux fonctionnalités moins prioritaires).
        if not self._enabled(feature.id):
            rt.next_at = None
            return
        delay = self._next_delay(feature, ok)
        rt.next_at = self._clock() + delay
        if feature.id == "minings":
            self.bot.log(f"Forages : prochain essai prévu le {when(time.time() + delay)} (Paris).",
                         event=True, feature=feature.id)

    def _next_delay(self, feature: Feature, ok: bool) -> float:
        """Les fins de file observées par Optimisation peuvent avancer le prochain contrôle."""
        if feature.self_timed:
            return self._self_timed_delay(feature)
        if feature.next_due is not None:
            delay = self._hybrid_delay(feature)
        else:
            delay = self._draw_delay(feature.id)
        if ok and (control := self._pilot(feature.id)):
            remaining = control.next_queue.get(feature.id, 0) - time.time()
            if remaining > 0:
                delay = min(delay, max(HYBRID_MIN_SECONDS, remaining) + self._rng.uniform(*HYBRID_JITTER_SECONDS))
        return delay

    async def test_failure_alert(self) -> bool:
        """Même envoi dans le salon qu'un échec réel, sans exécuter la fonctionnalité."""
        return await self._notify_failure(None, ("Aucune action de jeu effectuée.",))

    async def _notify_failure(self, feature: Feature | None, failures: tuple[str, ...]) -> bool:
        details = "\n".join(f"• {reason[:450]}" for reason in failures[:3])
        if len(failures) > 3:
            details += f"\n… et {len(failures) - 3} autre(s) incident(s) dans le journal."
        title = "🧪 **TEST — simulation d’échec**" if feature is None else f"⚠️ **{feature.label}** — échec"
        try:
            sent = await self.bot.on_alert(f"{title} le {when(time.time())}\n{details}")
        except Exception:  # Une panne Discord ne doit pas masquer l'échec du jeu.
            sent = False
        if sent:
            label = "Test" if feature is None else feature.label
            self.bot.log(f"Discord : message accepté dans le salon ({label}).", event=True, feature="" if feature is None else feature.id)
        elif sent is False:
            self.bot.log("Discord : alerte d’échec non envoyée. Vérifiez la connexion, le salon et le droit d’y écrire.",
                         "warn", event=True, feature="" if feature is None else feature.id)
        return bool(sent)

    def _self_timed_delay(self, feature: Feature) -> float:
        """Relance automatique : prochain passage à l'heure donnée par la fonctionnalité (fin de mission + délai du
        joueur), au plus tôt dans une minute, au plus tard à la vérification de secours."""
        try:
            due = feature.next_due(self.bot) if feature.next_due else None
        except Exception as exc:
            self.bot.log(technical_error(exc, f"{feature.label} — heure de relance indisponible, contrôle de secours"), event=True, feature=feature.id)
            due = None
        fallback = self._recheck_seconds(feature)
        if due is None:
            # Sans heure attendue, ne jamais repasser serait définitif : on garde au moins la vérification par défaut.
            return fallback or SELF_TIMED_FALLBACK_SECONDS
        wait = max(due - time.time(), SELF_TIMED_MIN_SECONDS)
        return min(wait, fallback) if fallback else wait

    def _hybrid_delay(self, feature: Feature) -> float:
        """Minuteur du jeu avec contrôle du joueur : prochain passage à l'heure annoncée par la fonctionnalité (plus un petit délai
        au hasard). Si elle attend quelque chose d'inconnu (`needs_loop`, ex. des ressources) ou ne connaît aucune heure, le
        minuteur du joueur (minimum / maximum) s'applique ; l'heure annoncée passe devant si elle tombe avant."""
        loop = self._draw_delay(feature.id)
        try:
            due = feature.next_due(self.bot) if feature.next_due else None
            waits = True if feature.needs_loop is None else bool(feature.needs_loop(self.bot))
        except Exception as exc:
            self.bot.log(technical_error(exc, f"{feature.label} — heure de relance indisponible, minuteur du joueur"), event=True, feature=feature.id)
            return loop
        if due is None:
            return loop
        until = max(due - time.time(), HYBRID_MIN_SECONDS) + self._rng.uniform(*HYBRID_JITTER_SECONDS)
        return min(until, loop) if waits else min(until, HYBRID_SAFETY_SECONDS)

    def _recheck_seconds(self, feature: Feature) -> float:
        """Vérification de secours choisie par le joueur, en secondes ; 0 : désactivée. Réglage illisible : 30 minutes."""
        try:
            minutes = feature.recheck_minutes(self.bot) if feature.recheck_minutes else None
        except Exception as exc:
            self.bot.log(technical_error(exc, f"{feature.label} — minuteur illisible, contrôle de secours"), event=True, feature=feature.id)
            minutes = None
        if not isinstance(minutes, int) or minutes < 0:
            return SELF_TIMED_FALLBACK_SECONDS
        return minutes * 60.0

    async def _loop(self) -> None:
        while self._on:
            try:
                ran = await self.step()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.bot.log(technical_error(exc, "Ordonnanceur"), "error", event=True)
                ran = False
            if ran and self._on and self._due() is not None:
                await asyncio.sleep(self._rng.uniform(*self._gap))  # pause entre deux fonctionnalités consécutives
            elif not ran:
                await asyncio.sleep(self._tick)

    # ------------------------------------------------------------------ état affiché
    def activity(self) -> dict:
        """Ce que fait le bot à cet instant (affiché à côté du bouton ON/OFF) :
        - « running » : un passage est en cours (`feature`) ;
        - « stopping » : bot sur OFF, mais le passage en cours se termine ;
        - « blocked » : un passage est dû mais ne peut pas démarrer (`reason`) ;
        - « idle » : rien en cours, en attente du minuteur de la prochaine fonctionnalité (`next`, ou None) ;
        - « paused » : bot sur OFF pour une durée, reprise à `until` (heure française), dans `left_s` secondes ;
        - « off » : bot sur OFF, rien ne tourne."""
        running = next((fid for fid in self.store.order if self._runtime[fid].running), None)
        if running is not None:
            f = self._features[running]
            return {"state": "running" if self._on else "stopping", "feature": {"id": f.id, "label": f.label}}
        if not self._on:
            pause = self.pause.info()
            return {"state": "paused", **pause} if pause else {"state": "off"}
        if self.waiting:
            return {"state": "blocked", "reason": self.waiting}
        return {"state": "idle", "next": self._next_timer()}

    def _resume_in(self, fid: str, paused: str | None) -> float | None:
        """Secondes avant que la fonctionnalité puisse lancer malgré ses horaires (0 : maintenant ; inf : aucune plage
        prévue ; None : le bot ne sait pas le dire, on se fie au seul minuteur)."""
        resume = getattr(self.bot, "feature_resume_in", None)
        if resume is None or not paused:
            return None
        try:
            wait = resume(fid)
        except Exception:  # noqa: BLE001 - heure illisible : on se fie au seul minuteur
            return None
        return float("inf") if wait is None else wait

    def _next_timer(self) -> dict | None:
        """Fonctionnalité qui lancera réellement le premier : son minuteur, ou le début de sa plage si elle est hors de
        ses horaires (une fonction bloquée jusqu'à demain ne masque pas celle qui passe dans une heure)."""
        now = self._clock()
        best: tuple[float, str, str | None] | None = None
        for fid in self._order():  # à égalité, l'ordre de priorité départage
            timer = self._timer_in(fid, now)
            if timer is None or not self._enabled(fid):
                continue
            paused = self._paused(fid)
            resume = self._resume_in(fid, paused)
            wait = timer if resume is None else max(timer, resume)
            if best is None or wait < best[0]:
                best = (wait, fid, paused if resume is None or resume > timer else None)  # « paused » : encore bloquée à son tour
        if best is None:
            return None
        wait, fid, paused = best
        nxt = {"id": fid, "label": self._features[fid].label, "in_s": None if wait == float("inf") else wait}
        if paused:
            nxt["paused"] = paused
        return nxt

    def summary(self) -> dict:
        now = self._clock()
        items = []
        control = getattr(self.bot, "optimisation", None)
        for fid in self.store.order:
            f, rt, entry = self._features[fid], self._runtime[fid], self.store.get(fid)
            items.append({
                "id": fid,
                "label": f.label,
                "description": f.description,
                "optimised": bool(control and control.manages(fid)),
                "effective": self._enabled(fid),
                "timer_label": f.timer_label,
                "self_timed": f.self_timed,
                "game_timed": not f.self_timed and f.next_due is not None,  # repasse à l'heure du jeu ; le minuteur sert de contrôle
                **entry,
                "running": rt.running,
                "next_in_s": self._timer_in(fid, now),
                "last_at": rt.last_at,
                "last_result": rt.last_result,
                "last_ok": rt.last_ok,
                "last_optimised": rt.last_optimised,
                "paused": self._paused(fid) if self._enabled(fid) else None,
            })
        return {
            "bot_on": self._on,
            "stopping": not self._on and any(r.running for r in self._runtime.values()),
            "waiting": self.waiting,
            "activity": self.activity(),
            "persistent": self.store.persistent,
            "features": items,
        }

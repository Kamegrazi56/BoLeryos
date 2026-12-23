"""Évènement de Fouilles (GRAZI-289), côté jeu : recherche manuelle de l'évènement, lecture de sa progression à chaque passage
des Fouilles et durée de chaque Fouille. Les règles de choix, sans accès au jeu, sont dans `excavation_event`.

Réutilisable d'un évènement à l'autre : le joueur clique « Rechercher l'évènement » (onglet de l'évènement) quand un nouvel
évènement de Fouilles est annoncé ; le bot ouvre la page Missions, lit la mémoire du jeu et retient le prochain évènement de
Fouilles. Ensuite, les passages des Fouilles ne suivent que cet évènement (identifiant retenu) : avant l'ouverture, Fouilles de
24 h qui finissent après l'ouverture (si la case est cochée) ; pendant l'évènement, durée choisie pour les objectifs.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from playwright.async_api import Error as PlaywrightError

from . import planning
from .excavation_strategy import EARLY_SECONDS, missing_duration, next_item, sixth_lane
from .excavation_event import (CACHE_KEY, READ_JS, active_event, after_event_night, approach_duration, choose_duration, has_duration_goals, next_event,
                               next_event_sleep, pre_event_duration, pre_summary, refresh_due, remaining, rotation_duration, summary, targets_of,
                               upcoming_event, veille_departure)
from .long_excavation import sleep_after
from .missions import MISSIONS_PATH
from .planets import GameUiError, Interrupted

EVENT_REFRESH_SECONDS = 15.0  # attente de la relecture des évènements par le jeu, après ouverture de la page Missions
SEEN_KEYS = ("title", "archetype", "availability", "starts_at", "ends_at")


def _opening_text(ts: float | None) -> str:
    return datetime.fromtimestamp(ts, planning.TIMEZONE).strftime("%d/%m à %H:%M") if ts else "?"


class ExcavationEventMixin:
    """À mélanger avec ExcavationPass (page, bot, store, _goto…). État d'un passage : `_event` (évènement suivi en cours) ou
    `_pre` (évènement suivi, ouverture dans moins de 24 h)."""

    _event: dict | None = None
    _pre: dict | None = None
    _coming: dict | None = None  # évènement suivi pas encore commencé (veille cochée) : départs de la veille à préparer
    seen: list[dict] = []  # évènements lus dans la mémoire du jeu (nom, type, état, début, fin), pour l'interface
    searching = False  # recherche manuelle en cours

    # ------------------------------------------------------------------ recherche manuelle
    async def search_event(self) -> dict:
        """Bouton « Rechercher l'évènement » : ouvre la page Missions, relit la mémoire du jeu et retient l'évènement de Fouilles
        en cours, sinon le prochain annoncé. Ne lève jamais : le résultat (ou la raison de l'échec) est dans `search_note`."""
        if self.searching:
            return self.store.event() or {}
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            return self._remember_search(None, f"Recherche impossible : {reason}.")
        self.searching = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                before = await self.page.evaluate(READ_JS, CACHE_KEY)
                await self._goto(MISSIONS_PATH)
                cache = await self._newer_cache(before)
            found = next_event(cache, time.time())
            self.seen = [{k: e.get(k) for k in SEEN_KEYS} for e in cache.get("entries") or []]
            note = (f"Trouvé : « {found['title']} », ouverture le {_opening_text(found['starts_at'])}, fin le {_opening_text(found['ends_at'])}."
                    if found else "Aucun évènement de Fouilles en cours ni annoncé dans le jeu.")
            return self._remember_search(found, note)
        except (Interrupted, GameUiError, PlaywrightError) as exc:
            return self._remember_search(None, f"Recherche impossible : {str(exc).splitlines()[0][:160]}.")
        finally:
            self.searching = False

    def _remember_search(self, found: dict | None, note: str) -> dict:
        """Garde le résultat de la recherche. Rien trouvé : l'évènement suivi auparavant est oublié (il n'existe plus dans le jeu),
        sauf si la recherche n'a pas pu se faire."""
        stamp = {"searched_at": time.time(), "search_note": note}
        previous = self.store.event() or {}
        if found is not None:
            base = summary(found, remaining(found, self.store.tracked())) if "families" in found else pre_summary(found)
            event = {**base, **stamp}
        elif note.startswith("Recherche impossible"):
            event = {**previous, **stamp}
        else:
            event = {"id": None, "title": "", "starts_at": None, "ends_at": None, "fetched_at": None, "goals": [], **stamp}
        self.store.set_event(event)
        self.bot.log(f"Fouilles : recherche de l'évènement — {note}", event=True)
        return self.store.event() or {}

    # ------------------------------------------------------------------ lecture à chaque passage
    async def _read_event(self, s: dict) -> dict | None:
        """Évènement suivi en cours, lu dans la mémoire du jeu (page Missions ouverte si sa progression a plus de 20 min).
        Prépare aussi `_pre` (ouverture dans moins de 24 h). None : case décochée, aucun évènement suivi, pas encore ouvert ou
        mémoire illisible (les Fouilles partent alors comme réglées, sauf la veille)."""
        self._pre = self._coming = None
        followed = self.store.event() or {}
        if not s.get("event_auto", True) or not followed.get("id"):
            return None
        now = time.time()
        if followed.get("ends_at") and followed["ends_at"] <= now:
            return None  # terminé : on attend une nouvelle recherche
        try:
            cache = await self.page.evaluate(READ_JS, CACHE_KEY)
            event = active_event(cache, now, followed["id"])
            if refresh_due(cache, event, now):
                await self._goto(MISSIONS_PATH)
                cache = await self._newer_cache(cache)
                event = active_event(cache, time.time(), followed["id"])
        except PlaywrightError as exc:  # page rechargée pendant la lecture : ce passage se fait sans l'évènement
            self.bot.log(f"Fouilles : évènements du jeu non lus ({str(exc).splitlines()[0][:120]}).", "warn", event=True)
            return None
        if cache.get("error"):
            self.bot.log("Fouilles : mémoire des évènements du jeu illisible, les Fouilles partent comme réglées.", "warn", event=True)
            return None
        self.seen = [{k: e.get(k) for k in SEEN_KEYS} for e in cache.get("entries") or []]
        return self._follow(followed, cache, event, s, now)

    def _follow(self, followed: dict, cache: dict, event: dict | None, s: dict, now: float) -> dict | None:
        """Met à jour l'évènement suivi (dates, objectifs) et décide du mode du passage : évènement, veille ou rien."""
        keep = {k: followed[k] for k in ("searched_at", "search_note") if k in followed}
        if event is not None:
            self.store.set_event({**summary(event, remaining(event, self.store.tracked())), **keep})
            return event
        coming = upcoming_event(cache, now, followed["id"])
        if coming is not None:  # les dates annoncées peuvent changer : on garde les dernières
            followed = {**pre_summary(coming), **keep}
            self.store.set_event(followed)
        starts = followed.get("starts_at")
        if s.get("event_pre", True) and starts and starts > now:
            self._coming = followed
            if pre_event_duration(False, now, starts, None) is not None:
                self._pre = followed
        return None

    # ------------------------------------------------------------------ départ de la veille (18/12/2026)
    def _add_sixth(self, wanted: list[dict], capacity: int) -> None:
        strategy = self.store.strategy()
        if not self._event or not strategy or strategy["event_id"] != self._event["id"]:
            return
        lane = sixth_lane(strategy, wanted, capacity)
        if lane:
            strategy["lanes"].append(lane)
            self.store.set_strategy(strategy)
            self.bot.log(f"Fouilles : sixième place ajoutée à l’évènement sur {lane['planet']}.", event=True)

    def _supplement(self, slot: dict) -> tuple[dict, dict] | None:
        if not self.store.event_running():
            return None
        strategy = self.store.strategy() or {}
        if strategy.get("event_id") != (self.store.event() or {}).get("id"):
            return None
        for lane in strategy.get("lanes", []):
            if (lane.get("supplement") and not lane.get("follow_list")
                    and (lane["planet"], lane["index"]) == (slot["planet"], slot["index"])
                    and all(it.get("launched") for it in lane["items"])):
                return strategy, lane
        return None

    def _supplement_hours(self, strategy: dict, tracked: list[dict], s: dict) -> int | None:
        if not self._event or self._event["id"] != strategy["event_id"]:
            return None
        return missing_duration(self._event, strategy, tracked, time.time(), s.get("event_margin_min", 60) * 60)

    def _planned(self, slot: dict) -> dict | None:
        """Prochaine Fouille prévue par la stratégie de l'évènement suivi pour cette place (None : pas de stratégie, ou épuisée)."""
        strategy, followed = self.store.strategy(), self.store.event() or {}
        if not strategy or strategy.get("event_id") != followed.get("id") or not self.store.get().get("event_auto", True):
            return None
        return next_item(strategy, slot["planet"], slot["index"])

    def _departure(self, slot: dict) -> float | None:
        """Heure où la place doit être libre : prochain départ prévu par la stratégie, sinon départ de la Fouille de 24 h de la
        veille (Mira : un peu plus tard, pour arriver à la même heure). None : rien à attendre."""
        planned = self._planned(slot)
        if planned is not None:
            return planned["start"]
        if self._coming is None:
            return None
        return veille_departure(self.store.event_arrival(), slot["mira"], self.store.mira_cut())

    def _hold_until(self, slot: dict, s: dict) -> float | None:
        """La Fouille libre attend le départ de la veille : toute durée possible finirait après lui (sa place doit être libre),
        ou c'est Mira, pas encore à son heure. None : elle peut partir."""
        now = time.time()
        wait = self.store.night_wait(slot)
        if wait:
            return now + wait
        # Le bot peut préparer le premier départ deux minutes avant son heure.
        if self.store.event_running(now) or self.store.event_running(now + EARLY_SECONDS):
            event = self.store.event()
            saved = self.store.strategy() or {}
            if saved.get("event_id") == event["id"]:
                for lane in saved["lanes"]:
                    if lane.get("follow_list") and (lane["planet"], lane["index"]) == (slot["planet"], slot["index"]):
                        item = next((it for it in lane["items"] if not it.get("launched")), None)
                        due = item["start"] if item else event["ends_at"]
                        return due if not item or now < due - EARLY_SECONDS else None
        departure = self._departure(slot)
        if departure is None or now >= departure - EARLY_SECONDS:
            return None
        hours = (self._long_slot(slot, s) or slot)["duration"]
        return departure if approach_duration(now, hours, departure, s["delay_min"] * 60) == 0 else None

    def _approach_slot(self, slot: dict, s: dict) -> dict | None:
        """Avant le départ de la veille : durée raccourcie pour que la place soit libre à temps. None : rien à changer."""
        departure = self._departure(slot)
        if departure is None:
            return None
        hours = approach_duration(time.time(), slot["duration"], departure, s["delay_min"] * 60)
        if not hours:
            return None
        self.bot.log(f"Fouilles : évènement — {slot['planet']}, Fouille {slot['index'] + 1} : {slot['duration']} h → {hours} h (place libre "
                     f"avant le départ de la veille, {_opening_text(departure)}).", event=True)
        return {**slot, "duration": hours}

    def event_wakes(self) -> list[float]:
        """Heures où le bot doit repasser : départs prévus par la stratégie, départs de la veille (Fouilles et Mira), à venir."""
        coming, now, s = self.store.event() or {}, time.time(), self.store.get()
        if not coming.get("id") or not coming.get("starts_at") or not s.get("event_auto", True):
            return []
        wakes = []
        if s.get("event_pre", True):
            arrival, cut = self.store.event_arrival(), self.store.mira_cut()
            wakes += [veille_departure(arrival, m, cut) for m in (False, True)]
        strategy = self.store.strategy() or {}
        if strategy.get("event_id") == coming["id"]:
            wakes += [it["start"] for ln in strategy["lanes"] for it in ln["items"] if not it.get("launched")]
        allowed = {after_event_night(t, coming) for t in wakes}
        if (strategy.get("event_id") == coming["id"] and strategy.get("specific_hours")
                and (s.get("event_schedule") or {}).get("enabled")):
            allowed.update(it["start"] for ln in strategy["lanes"] for it in ln["items"] if not it.get("launched"))
        return sorted(t for t in allowed if t > now)

    async def _newer_cache(self, old: dict) -> dict:
        """Attend que le jeu ait relu ses évènements (date de lecture plus récente) ; au-delà de 15 s, garde la dernière lecture."""
        end = time.monotonic() + EVENT_REFRESH_SECONDS
        cache = old
        while time.monotonic() < end:
            await asyncio.sleep(1.0)
            cache = await self.page.evaluate(READ_JS, CACHE_KEY)
            if (cache.get("fetched_at") or 0) > (old.get("fetched_at") or 0):
                break
        return cache

    # ------------------------------------------------------------------ durée d'une Fouille
    def _event_slot(self, slot: dict, s: dict, tracked: list[dict]) -> dict | None:
        """Pendant l'évènement suivi : la durée qui fait avancer les objectifs ; la veille : une Fouille qui finit après l'ouverture.
        None : ni l'un ni l'autre, ou aucune durée ne convient (la Fouille part comme réglée)."""
        planned = self._planned(slot)
        if planned is not None:  # la stratégie (calculée puis modifiée par le joueur) décide
            return self._strategy_slot(slot, planned)
        if self._pre is not None:
            return self._pre_slot(slot)
        if self._event is None:
            return None
        now = time.time()
        if not has_duration_goals(self._event):  # objectifs illisibles : chaque mission de durée avance quand même
            hours = rotation_duration(slot["index"] if not slot["mira"] else 0)
            if now + hours * 3600 + s.get("event_margin_min", 60) * 60 > self._event["ends_at"]:
                return None  # finirait après l'évènement
            self.bot.log(f"Fouilles : évènement — {slot['planet']}, Fouille {slot['index'] + 1} : {hours} h (objectifs non lus : "
                         "rotation des durées).", "warn", event=True)
            return {**slot, "duration": hours}
        left = remaining(self._event, tracked)
        margin = s.get("event_margin_min", 60) * 60
        choice = choose_duration(slot["mira"], left, now, self._event["ends_at"], next_event_sleep(now, self._sleep(now)), s["delay_min"] * 60, margin,
                                 targets_of(self._event))
        if choice is None:
            return None
        hours, why = choice
        rest = ", ".join(f"{k.removeprefix('duration_').replace('mira', 'Mira')} : {v}" for k, v in left.items() if v) or "aucun"
        self.bot.log(f"Fouilles : évènement — {slot['planet']}, Fouille {slot['index'] + 1} : {hours} h ({why} ; reste à faire : {rest}).", event=True)
        return {**slot, "duration": hours}

    def _strategy_slot(self, slot: dict, planned: dict) -> dict | None:
        """Fouille prévue par la stratégie : elle part avec sa durée, à son heure ou en retard si la place se libère tard.
        Avant son heure : None (la place attend, ou une Fouille plus courte qui finit avant part en attendant)."""
        if time.time() < planned["start"] - EARLY_SECONDS:
            return None
        late = time.time() - planned["start"]
        when = f", en retard de {int(late // 60)} min" if late > 5 * 60 else ""
        self.bot.log(f"Fouilles : stratégie — {slot['planet']}, Fouille {slot['index'] + 1} : {planned['hours']} h (prévue à "
                     f"{_opening_text(planned['start'])}{when}).", event=True)
        self._chosen = {**getattr(self, "_chosen", {}), (slot["planet"], slot["index"]): planned["start"]}
        return {**slot, "duration": planned["hours"]}

    def after_launch(self, slot: dict) -> None:
        """La Fouille prévue par la stratégie est partie : elle est marquée lancée (la suivante de la place sera la prochaine)."""
        start = getattr(self, "_chosen", {}).pop((slot["planet"], slot["index"]), None)
        if start is not None:
            self.store.mark_launched(slot["planet"], slot["index"], start)

    def _pre_slot(self, slot: dict) -> dict | None:
        """Avant l'ouverture : la Fouille finit juste après l'ouverture pour compter dès le début (24 h, Mira au plus court)."""
        departure = self._departure(slot)
        if departure is not None and time.time() < departure - EARLY_SECONDS:
            return None  # pas encore son heure (Mira part plus tard pour arriver à l'heure choisie) : durée réglée, raccourcie
        choice = pre_event_duration(slot["mira"], time.time(), self._pre["starts_at"], self.store.mira_cut())
        if choice is None:
            return None
        hours, why = choice
        self.bot.log(f"Fouilles : évènement — {slot['planet']}, Fouille {slot['index'] + 1} : {hours} h ({why} ; ouverture le "
                     f"{_opening_text(self._pre['starts_at'])}).", event=True)
        return {**slot, "duration": hours}

    def _sleep(self, now: float) -> tuple[float, float] | None:
        """(début de la pause, réveil) en secondes, du planning de l'évènement s'il s'applique, sinon du planning général.
        None : pas de pause à venir ou Fouilles hors planning."""
        own = self.store.event_schedule(now)  # planning propre aux Fouilles pendant l'évènement, s'il est coché
        if own is None and self.bot.scheduler.store.ignores_planning(self.feature_id):
            return None
        pause = sleep_after(own or self.bot.planning.get(), datetime.fromtimestamp(now, planning.TIMEZONE))
        return (pause[0].timestamp(), pause[1].timestamp()) if pause else None

"""Fonderie : envoi de recycleurs sur la Fonderie, X secondes après l'impact d'une attaque groupée (fonctionnalité semi-manuelle).

Le joueur fait trois gestes dans l'onglet : « Reconnaître l'attaque groupée » (lit Opérations), « Scanner les recycleurs » (stock de
chaque planète) puis « Programmer l'envoi » après avoir choisi les recycleurs. Le passage démarre quelques minutes avant l'heure
d'envoi (impact + délai), prépare la première planète (cible, quantités), amène la souris sur « Lancer » et clique à l'heure
dite ; les planètes suivantes partent aussitôt après, dans l'ordre de la liste. Un envoi déjà fait n'est jamais refait.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from .foundry import FoundryStore, build_operation, clamp_to_stock, pick_foundry, scan_planets_sentence
from .foundry_pages import FoundryPages
from .planets import GameUiError, Interrupted
from .planning import TIMEZONE

PREP_LEAD_SECONDS = 180.0  # le passage démarre 3 min avant l'heure d'envoi (un autre passage peut encore tourner à ce moment)
LATE_LIMIT_SECONDS = 900.0  # passé ce délai après l'heure d'envoi, on n'envoie plus (la Fonderie a changé, le champ a peut-être disparu)
READY_GRACE_SECONDS = 30.0  # « Lancer » reste grisé après l'heure : on le surveille ce temps-là (les débris peuvent arriver un instant après l'impact)
RETYPE_SECONDS = 5.0  # cible retapée toutes les 5 s tant que le bouton est grisé : la validation du jeu se refait à chaque saisie
RETRY_SECONDS = 30.0  # nouvel essai après une interruption (contrôle manuel, bot sur OFF…)


def _hms(ts: float) -> str:
    """Heure française (HH:MM:SS) d'un instant, quel que soit le fuseau du conteneur."""
    return datetime.fromtimestamp(ts, TIMEZONE).strftime("%H:%M:%S")


def _counts_text(counts: dict[str, int]) -> str:
    return " + ".join(f"{n} × {unit}" for unit, n in counts.items())


class FoundryPass(FoundryPages):
    """Passage « Fonderie » et gestes manuels de l'onglet."""

    def __init__(self, bot, store: FoundryStore) -> None:
        super().__init__(bot)
        self.store = store
        self.busy = ""  # lecture manuelle en cours (« reconnaissance » ou « scan »), pour l'interface

    def enabled(self) -> bool:
        return bool(self.bot.scheduler.store.get(self.feature_id)["enabled"])

    # ------------------------------------------------------------------ gestes manuels (lecture seule dans le jeu)
    async def _manual(self, what: str, job) -> str:
        """Lance une lecture manuelle : jamais en même temps qu'une fonctionnalité, jamais hors partie. Ne lève jamais."""
        if self.busy:
            return f"Une lecture est déjà en cours ({self.busy})."
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            return reason[0].upper() + reason[1:]
        self.busy = what
        try:
            async with self.bot.work:
                await self.bot.claim_bonus()
                return await job()
        except (Interrupted, GameUiError) as exc:
            self.bot.log(f"Fonderie : {what} impossible ({exc}).", "warn", event=True)
            return f"Lecture impossible : {exc}"
        finally:
            self.busy = ""

    async def recognize(self, source: str = "manuel") -> str:
        return await self._manual("reconnaissance", lambda: self._recognize(source))

    async def _recognize(self, source: str) -> str:
        raws = await self.read_operations()
        now = time.time()
        operations = [op for raw in raws if (op := build_operation(raw, now))]
        chosen, total = pick_foundry(operations, now)
        if chosen is None:
            if not raws:
                return "Aucune attaque groupée n'est affichée dans Opérations."
            if not operations:
                return "Une attaque groupée est affichée, mais sa cible ou son heure d'engagement est illisible."
            if total == 0:
                return f"{len(operations)} attaque(s) groupée(s) affichée(s), aucune sur une Fonderie."
            return "L'attaque groupée sur la Fonderie est déjà engagée : trop tard pour la programmer."
        self.store.set_state(operation=chosen)
        more = f" ({total} attaques sur une Fonderie : la plus proche est retenue)" if total > 1 else ""
        self.bot.log(f"Fonderie : attaque groupée reconnue ({source}) — {chosen['target']}, {chosen['address']}, impact à "
                     f"{_hms(chosen['engagement_at'])}{more}. {chosen['note']}".strip(), event=True)
        return (f"{chosen['target']} ({chosen['address']}) : impact à {_hms(chosen['engagement_at'])}{more}. "
                + (f"Attention : {chosen['note']}." if chosen["note"] else ""))

    async def scan(self, source: str = "manuel") -> str:
        return await self._manual("scan", lambda: self._scan(source))

    async def _scan(self, source: str) -> str:
        """Relève le stock de recycleurs de chaque planète (lecture seule) et garde seulement celles qui en ont."""
        found: list[dict] = []
        problems: list[str] = []
        await self.open_recycling()
        for planet in self._planets():
            try:
                stock = await self.stock_of(planet)
            except GameUiError as exc:
                problems.append(f"{planet} : {exc}")
                continue
            if any(stock.values()):
                found.append({"name": planet, "stocks": stock})
        self.store.set_state(scan={"read_at": time.time(), "planets": found})
        self._reconcile_selection(found)
        self.bot.log(f"Fonderie : recycleurs relevés ({source}) — {scan_planets_sentence(found) or 'aucune planète n’en a'}"
                     + (f" ; planètes non lues : {' ; '.join(problems)}" if problems else "") + ".",
                     "warn" if problems else "info", event=True)
        note = f" Planètes non lues : {' ; '.join(problems)}." if problems else ""
        return (f"{len(found)} planète(s) avec des recycleurs.{note}" if found else f"Aucune planète n'a de recycleur.{note}")

    def _planets(self) -> list[str]:
        names = [p["name"] for p in self.bot.supervisor.scanned_planets]
        return names or self.bot.supervisor.prefs.get()["catalog"]["planets"]

    def _reconcile_selection(self, planets: list[dict]) -> None:
        """Après un relevé : la sélection ne garde que les planètes encore listées, ramenée au stock lu."""
        stock = {p["name"]: p["stocks"] for p in planets}
        kept = {name: clamp for name, counts in self.store.state()["selection"].items()
                if name in stock and (clamp := clamp_to_stock(counts, stock[name]))}
        self.store.set_state(selection=kept)

    # ------------------------------------------------------------------ programmation
    def arm(self) -> str:
        """« Programmer l'envoi » : impact reconnu + recycleurs choisis. Renvoie une phrase pour l'interface."""
        if not self.enabled():
            return "La Fonderie est désactivée : activez-la d'abord (interrupteur de l'onglet)."
        state = self.store.state()
        operation, now = state["operation"], time.time()
        if not operation:
            return "Reconnaissez d'abord l'attaque groupée."
        order = [p["name"] for p in (state["scan"] or {}).get("planets", [])]
        planets = [{"name": n, "counts": state["selection"][n], "status": ""} for n in order if n in state["selection"]]
        if not planets:
            return "Choisissez d'abord des recycleurs à envoyer."
        delay = self.store.get()["delay_s"]
        if operation["engagement_at"] + delay <= now:
            return "L'heure d'envoi est déjà passée : reconnaissez l'attaque groupée suivante."
        armed = self.store.arm(operation, planets, delay, now)
        self.bot.log(f"Fonderie : envoi programmé à {_hms(armed['send_at'])} (impact {_hms(operation['engagement_at'])} + {delay} s), "
                     f"{len(planets)} planète(s).", event=True, kind="launch")
        self.bot.scheduler.wake(self.feature_id)
        suffix = "" if self.bot.scheduler.on else " Le bot est sur OFF : il doit être sur ON avant cette heure."
        return f"Envoi programmé à {_hms(armed['send_at'])}.{suffix}"

    def disarm(self) -> str:
        if self.store.state()["armed"] is None:
            return "Aucun envoi programmé."
        self.store.set_state(armed=None)
        self.bot.log("Fonderie : envoi programmé annulé.", event=True)
        return "Envoi annulé."

    def next_due(self) -> float | None:
        """Heure du prochain passage utile : 3 min avant l'envoi (ou le nouvel essai prévu). None : rien de programmé."""
        armed = self.store.state()["armed"]
        if armed is None:
            return None
        return armed.get("retry_at") or armed["send_at"] - PREP_LEAD_SECONDS

    # ------------------------------------------------------------------ passage
    async def run_pass(self) -> str:
        armed, now = self.store.state()["armed"], time.time()
        if armed is None:
            return "aucun envoi programmé"
        if now < (armed.get("retry_at") or armed["send_at"] - PREP_LEAD_SECONDS):
            return f"envoi programmé à {_hms(armed['send_at'])}, préparation à {_hms(self.next_due() or now)}"
        if now > armed["send_at"] + LATE_LIMIT_SECONDS:
            return self._finish(armed, "trop tard : l'heure d'envoi est dépassée de plus de "
                                f"{int(LATE_LIMIT_SECONDS // 60)} min, rien n'a été envoyé")
        try:
            return await self._execute(armed)
        except Interrupted as exc:
            return self._retry(armed, f"interrompu ({exc})")
        except GameUiError as exc:
            self.bot.log(f"Fonderie : {exc}.", "warn", event=True)
            return self._retry(armed, f"arrêté ({exc})")

    def _retry(self, armed: dict, why: str) -> str:
        """L'envoi reste programmé : nouvel essai bientôt (les planètes déjà envoyées ne sont pas refaites)."""
        self.store.set_state(armed={**self.store.state()["armed"], "retry_at": time.time() + RETRY_SECONDS})
        return f"{why}, nouvel essai dans {int(RETRY_SECONDS)} s"

    async def _execute(self, armed: dict) -> str:
        await self.bot.claim_bonus()
        armed = await self._recheck_impact(armed)
        for index, planet in enumerate(armed["planets"]):
            if planet["status"]:
                continue
            outcome = await self._send_from(planet, armed)
            armed = self.store.state()["armed"]
            armed["planets"][index] = {**planet, **outcome}
            self.store.set_state(armed=armed)
        return self._finish(armed)

    async def _recheck_impact(self, armed: dict) -> dict:
        """Relit l'attaque avant l'impact : si l'heure a changé, l'heure d'envoi suit. Attaque introuvable : on continue (le jeu
        grise « Lancer » s'il n'y a pas de débris, rien ne part alors)."""
        operation = armed["operation"]
        if time.time() >= operation["engagement_at"] - 5:
            return armed
        found = [op for raw in await self.read_operations() if (op := build_operation(raw, time.time()))]
        same = next((op for op in found if op["address"] == operation["address"]), None)
        if same is None:
            self.bot.log("Fonderie : l'attaque groupée n'est plus affichée avant l'impact (annulée ?), envoi tenté quand même.", "warn", event=True)
            return armed
        if abs(same["engagement_at"] - operation["engagement_at"]) > 2:
            self.bot.log(f"Fonderie : l'impact a changé ({_hms(operation['engagement_at'])} → {_hms(same['engagement_at'])}).", "warn", event=True)
        armed = {**armed, "operation": same, "send_at": same["engagement_at"] + armed["delay_s"]}
        self.store.set_state(armed=armed)
        return armed

    async def _send_from(self, planet: dict, armed: dict) -> dict:
        """Prépare la planète, attend l'heure d'envoi, clique « Lancer ». Renvoie {status, note, counts, sent_at}."""
        address, send_at = armed["operation"]["address"], armed["send_at"]
        try:
            stock = await self.stock_of(planet["name"])
            counts = clamp_to_stock(planet["counts"], stock)
            if not counts:
                return {"status": "skipped", "note": "plus de recycleurs sur la planète"}
            if not await self.fill_target(address):
                return {"status": "failed", "note": f"cible {address} non acceptée par le champ « Cible »"}
            shown = await self.set_counts(counts)
            counts = {unit: n for unit, n in shown.items() if n > 0}
            if not counts:
                return {"status": "failed", "note": "quantités refusées par le jeu"}
            if send_at - time.time() > 0.5:
                await self.arm_launch()
            await self._wait_until(send_at)
            return await self._launch(planet["name"], address, send_at, stock, counts)
        except GameUiError as exc:
            return {"status": "failed", "note": str(exc)}

    async def _wait_until(self, moment: float) -> None:
        """Attend l'heure d'envoi par pas d'une seconde (le contrôle manuel ou l'arrêt du bot interrompent l'attente)."""
        while (left := moment - time.time()) > 0:
            await self._guard()
            await asyncio.sleep(min(left, 1.0))

    async def _launch(self, name: str, address: str, send_at: float, stock: dict, counts: dict) -> dict:
        deadline, last_typed = send_at + READY_GRACE_SECONDS, 0.0  # 0 : si « Lancer » est grisé à l'heure dite, la cible est retapée tout de suite
        while not await self.is_ready():
            if time.time() >= deadline:
                return {"status": "failed", "counts": counts, "note": f"« Lancer » reste bloqué ({await self.blocked_reason()})"}
            if time.time() - last_typed >= RETYPE_SECONDS:
                await self.fill_target(address)
                last_typed = time.time()
            await asyncio.sleep(0.3)
        clicked = time.time()
        await self.click_launch()
        if not await self.confirm_sent(stock, counts):
            return {"status": "failed", "counts": counts, "note": "clic fait mais le stock n'a pas baissé (départ non constaté)"}
        late = clicked - send_at
        self.bot.log(f"Fonderie : {_counts_text(counts)} de « {name} » envoyés vers {address} ({late:+.1f} s par rapport à l'heure prévue).",
                     event=True, kind="launch")
        return {"status": "sent", "counts": counts, "sent_at": clicked, "late_s": round(late, 1), "note": f"{late:+.1f} s"}

    def _finish(self, armed: dict, note: str = "") -> str:
        planets = self.store.state()["armed"]["planets"] if self.store.state()["armed"] else armed["planets"]
        sent = [p for p in planets if p["status"] == "sent"]
        summary = note or f"{len(sent)} planète(s) sur {len(planets)} envoyée(s)"
        self.store.set_state(armed=None, result={"at": time.time(), "address": armed["operation"]["address"], "send_at": armed["send_at"],
                                                 "planets": planets, "summary": summary})
        for p in planets:
            if p["status"] and p["status"] != "sent":
                self.bot.log(f"Fonderie : « {p['name']} » non envoyée ({p.get('note', '')}).", "warn", event=True)
        self.bot.log(f"Fonderie : {summary}.", "info" if sent else "warn", event=True, kind="launch" if sent else "attention")
        return summary

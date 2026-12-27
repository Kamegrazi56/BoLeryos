"""Fonderie : fait ARRIVER des recycleurs sur la cible X secondes après l'impact d'une attaque groupée (fonctionnalité semi-manuelle).

Le joueur saisit les coordonnées de la cible (la Fonderie change de place à chaque événement) et le délai X, puis fait trois gestes :
« Reconnaître l'attaque groupée » (lit l'heure d'impact dans Opérations), « Scanner les recycleurs » (stock de chaque planète) et
« Programmer l'envoi ». Arrivée voulue = impact + X ; départ de chaque planète = arrivée voulue − son temps de trajet, lu dans le jeu.

Relevé sur Kael (09/12) : avant l'impact, le jeu refuse la cible en mode Débris (« Impossible de vérifier la destination »), donc pas de
trajet lisible. Le plan affiche alors « trajet connu seulement après l'impact » ; le bot mesure le trajet dès que le jeu accepte la cible,
puis part à arrivée − trajet (tout de suite si c'est déjà passé : l'arrivée est alors en retard, et le journal le dit).
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from .foundry import FoundryStore, build_operation, clamp_to_stock, depart_time, pick_foundry, plan_sentence, scan_planets_sentence
from .foundry_pages import FoundryPages
from .planets import GameUiError, Interrupted
from .planning import TIMEZONE

PREP_LEAD_SECONDS = 180.0  # le passage démarre 3 min avant le premier départ (un autre passage peut encore tourner à ce moment)
LATE_LIMIT_SECONDS = 900.0  # passé ce délai après l'arrivée voulue, on n'envoie plus
READY_GRACE_SECONDS = 30.0  # « Lancer » reste grisé après l'heure : on le surveille ce temps-là
TRAVEL_GRACE_SECONDS = 90.0  # trajet toujours illisible après l'impact : on attend la cible au plus ce temps-là
RETYPE_SECONDS = 5.0  # cible retapée toutes les 5 s tant que le jeu la refuse ou que « Lancer » est grisé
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
        self.busy = ""  # lecture manuelle en cours (« reconnaissance », « scan » ou « calcul des trajets »), pour l'interface

    def enabled(self) -> bool:
        return bool(self.bot.scheduler.store.get(self.feature_id)["enabled"])

    # ------------------------------------------------------------------ gestes manuels
    async def _manual(self, what: str, job) -> str:
        """Lance un geste manuel : jamais en même temps qu'une fonctionnalité, jamais hors partie. Ne lève jamais."""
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
                + (f"Attention : {chosen['note']}. " if chosen["note"] else "") + self._target_warning(chosen))

    def _target_warning(self, operation: dict) -> str:
        """Avertit (sans rien changer) si la cible saisie par le joueur n'est pas l'adresse de l'attaque reconnue."""
        target = self.store.get()["target"]
        if target and target != operation["address"]:
            return f"Attention : votre cible ({target}) n'est pas l'adresse de l'attaque ({operation['address']})."
        return ""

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
    def _arm_problem(self) -> str | None:
        if not self.enabled():
            return "La Fonderie est désactivée : activez-la d'abord (interrupteur de l'onglet)."
        state, settings = self.store.state(), self.store.get()
        if not settings["target"]:
            return "Saisissez d'abord les coordonnées de la cible (ex. B18 55 83) et enregistrez."
        if not state["operation"]:
            return "Reconnaissez d'abord l'attaque groupée."
        if not state["selection"]:
            return "Choisissez d'abord des recycleurs à envoyer."
        if state["operation"]["engagement_at"] + settings["delay_s"] <= time.time():
            return "L'heure d'arrivée voulue est déjà passée : reconnaissez l'attaque groupée suivante."
        return None

    async def arm(self) -> str:
        """« Programmer l'envoi » : mesure le trajet de chaque planète choisie, calcule son départ et programme le tout."""
        problem = self._arm_problem()
        return problem or await self._manual("calcul des trajets", self._plan_and_arm)

    async def _plan_and_arm(self) -> str:
        state, settings = self.store.state(), self.store.get()
        operation = state["operation"]
        arrive_at = operation["engagement_at"] + settings["delay_s"]
        order = [p["name"] for p in (state["scan"] or {}).get("planets", []) if p["name"] in state["selection"]]
        await self.open_recycling()
        planets = [await self._measure(name, state["selection"][name], settings["target"], arrive_at) for name in order]
        if not any(not p["status"] for p in planets):
            return "Aucune planète utilisable : " + " ; ".join(f"{p['name']} ({p['note']})" for p in planets) + "."
        armed = self.store.arm(operation, planets, settings, time.time())
        sentence = plan_sentence(planets, arrive_at, _hms)
        self.bot.log(f"Fonderie : envoi programmé — {sentence}", event=True, kind="launch")
        self.bot.scheduler.wake(self.feature_id)
        off = "" if self.bot.scheduler.on else " Le bot est sur OFF : il doit être sur ON avant le premier départ."
        return f"Envoi programmé. {sentence}{off}" + (" " + self._target_warning(armed["operation"])).rstrip()

    async def _measure(self, name: str, wanted: dict, target: str, arrive_at: float) -> dict:
        """Une planète du plan : stock lu, cible et quantités saisies (rien n'est lancé), trajet lu s'il est affiché."""
        entry = {"name": name, "counts": wanted, "travel_s": None, "depart_at": None, "status": "", "note": ""}
        try:
            counts = clamp_to_stock(wanted, await self.stock_of(name))
            if not counts:
                return {**entry, "status": "skipped", "note": "plus de recycleurs sur la planète"}
            await self.fill_target(target)
            requested = _counts_text(counts)
            counts = {unit: n for unit, n in (await self.set_counts(counts)).items() if n > 0}
            travel = await self.read_travel()
        except GameUiError as exc:
            return {**entry, "status": "failed", "note": str(exc)}
        note = "" if travel else "trajet illisible : le jeu refuse la cible avant l'impact ? il sera mesuré juste après"
        return {**entry, "counts": counts, "travel_s": travel, "depart_at": depart_time(arrive_at, travel), "note": note}

    def disarm(self) -> str:
        if self.store.state()["armed"] is None:
            return "Aucun envoi programmé."
        self.store.set_state(armed=None)
        self.bot.log("Fonderie : envoi programmé annulé.", event=True)
        return "Envoi annulé."

    def _start_at(self, armed: dict) -> float:
        """Début du passage : 3 min avant le premier départ (impact pour une planète dont le trajet n'est pas encore connu)."""
        impact = armed["operation"]["engagement_at"]
        starts = [p["depart_at"] if p.get("depart_at") else impact for p in armed["planets"] if not p["status"]]
        return min(starts or [impact]) - PREP_LEAD_SECONDS

    def next_due(self) -> float | None:
        """Heure du prochain passage utile (ou du nouvel essai prévu). None : rien de programmé."""
        armed = self.store.state()["armed"]
        return None if armed is None else (armed.get("retry_at") or self._start_at(armed))

    # ------------------------------------------------------------------ passage
    async def run_pass(self) -> str:
        armed, now = self.store.state()["armed"], time.time()
        if armed is None:
            return "aucun envoi programmé"
        if now > armed["arrive_at"] + LATE_LIMIT_SECONDS:
            return self._finish(armed, f"trop tard : l'arrivée voulue est dépassée de plus de {int(LATE_LIMIT_SECONDS // 60)} min, "
                                       "rien n'a été envoyé")
        due = self.next_due() or now
        if now < due:
            return f"arrivée voulue à {_hms(armed['arrive_at'])}, préparation à {_hms(due)}"
        try:
            return await self._execute(armed)
        except Interrupted as exc:
            return self._retry(f"interrompu ({exc})")
        except GameUiError as exc:
            self.bot.log(f"Fonderie : {exc}.", "warn", event=True, kind="failure")
            return self._retry(f"arrêté ({exc})")

    def _retry(self, why: str) -> str:
        """L'envoi reste programmé : nouvel essai bientôt (les planètes déjà envoyées ne sont pas refaites)."""
        self.store.set_state(armed={**self.store.state()["armed"], "retry_at": time.time() + RETRY_SECONDS})
        return f"{why}, nouvel essai dans {int(RETRY_SECONDS)} s"

    async def _execute(self, armed: dict) -> str:
        await self.bot.claim_bonus()
        armed = await self._recheck_impact(armed)
        pending = sorted((i for i, p in enumerate(armed["planets"]) if not p["status"]),
                         key=lambda i: (armed["planets"][i].get("depart_at") is None, armed["planets"][i].get("depart_at") or 0))
        for index in pending:  # départs dans l'ordre des heures : la planète la plus lointaine d'abord
            outcome = await self._send_from(armed["planets"][index], armed)
            armed = self.store.state()["armed"]
            armed["planets"][index] = {**armed["planets"][index], **outcome}
            self.store.set_state(armed=armed)
        return self._finish(armed)

    async def _recheck_impact(self, armed: dict) -> dict:
        """Relit l'attaque avant l'impact : si l'heure a changé, l'arrivée voulue et les départs suivent. Attaque introuvable : on
        continue avec l'heure connue (le jeu grise « Lancer » s'il n'y a pas de débris, rien ne part alors)."""
        operation = armed["operation"]
        if time.time() >= operation["engagement_at"] - 5:
            return armed
        found = [op for raw in await self.read_operations() if (op := build_operation(raw, time.time()))]
        same = next((op for op in found if op["address"] == operation["address"]), None)
        if same is None:
            self.bot.log("Fonderie : l'attaque groupée n'est plus affichée avant l'impact (annulée ?), envoi tenté quand même.", "warn", event=True)
            return armed
        shift = same["engagement_at"] - operation["engagement_at"]
        if abs(shift) <= 2:
            return armed
        self.bot.log(f"Fonderie : l'impact a changé ({_hms(operation['engagement_at'])} → {_hms(same['engagement_at'])}).", "warn", event=True)
        arrive_at = same["engagement_at"] + armed["delay_s"]
        planets = [{**p, "depart_at": depart_time(arrive_at, p["travel_s"])} if not p["status"] else p for p in armed["planets"]]
        armed = {**armed, "operation": same, "arrive_at": arrive_at, "planets": planets}
        self.store.set_state(armed=armed)
        return armed

    async def _send_from(self, planet: dict, armed: dict) -> dict:
        """Prépare la planète, relit le trajet, attend l'heure de départ, clique « Lancer ». Renvoie {status, note, counts, …}."""
        target, arrive_at = armed["target"], armed["arrive_at"]
        try:
            stock = await self.stock_of(planet["name"])
            counts = clamp_to_stock(planet["counts"], stock)
            if not counts:
                return {"status": "skipped", "note": "plus de recycleurs sur la planète"}
            if not await self.fill_target(target):
                return {"status": "failed", "note": f"cible {target} non acceptée par le champ « Cible »"}
            counts = {unit: n for unit, n in (await self.set_counts(counts)).items() if n > 0}
            if not counts:
                return {"status": "failed", "note": f"aucune quantité retenue par le jeu pour {requested}"}
            travel = await self._travel_now(planet, armed)
            if travel is None:
                return {"status": "failed", "counts": counts, "note": f"trajet illisible : « {await self.blocked_reason()} »"}
            depart_at = arrive_at - travel
            if depart_at - time.time() > 0.5:
                await self.arm_launch()
            await self._wait_until(depart_at)
            return await self._launch(planet["name"], target, depart_at, travel, stock, counts, arrive_at)
        except GameUiError as exc:
            return {"status": "failed", "note": str(exc)}

    async def _travel_now(self, planet: dict, armed: dict) -> int | None:
        """Trajet de la planète au moment du départ : relu s'il est affiché ; sinon, avant l'impact, on attend que le jeu accepte la cible
        (la cible est retapée toutes les 5 s) ; en dernier recours, le trajet mesuré à la programmation."""
        travel = await self.read_travel(1.0)
        if travel:
            return travel
        impact = armed["operation"]["engagement_at"]
        await self._wait_until(impact)
        deadline, typed = max(time.time(), impact) + TRAVEL_GRACE_SECONDS, time.time()
        while not travel and time.time() < deadline:
            if time.time() - typed >= RETYPE_SECONDS:
                await self.fill_target(armed["target"])
                typed = time.time()
            travel = await self.read_travel(1.0)
        return travel or planet.get("travel_s")

    async def _wait_until(self, moment: float) -> None:
        """Attend l'heure voulue par pas d'une seconde (le contrôle manuel ou l'arrêt du bot interrompent l'attente)."""
        while (left := moment - time.time()) > 0:
            await self._guard()
            await asyncio.sleep(min(left, 1.0))

    async def _launch(self, name: str, target: str, depart_at: float, travel: int, stock: dict, counts: dict, arrive_at: float) -> dict:
        deadline, last_typed = max(depart_at, time.time()) + READY_GRACE_SECONDS, 0.0  # 0 : cible retapée tout de suite si « Lancer » est grisé
        while not await self.is_ready():
            if time.time() >= deadline:
                return {"status": "failed", "counts": counts, "note": f"« Lancer » reste bloqué ({await self.blocked_reason()})"}
            if time.time() - last_typed >= RETYPE_SECONDS:
                await self.fill_target(target)
                last_typed = time.time()
            await asyncio.sleep(0.3)
        announced = (await self.read_arrival())["arrival"]
        clicked = time.time()
        await self.click_launch()
        if not await self.confirm_sent(stock, counts):
            return {"status": "failed", "counts": counts, "note": f"départ non confirmé après le clic — envoi {_counts_text(counts)}, stock initial {_counts_text(stock)}, aucune baisse constatée"}
        gap = clicked + travel - arrive_at  # écart d'arrivée par rapport à l'heure voulue (positif : en retard)
        self.bot.log(f"Fonderie : {_counts_text(counts)} de « {name} » envoyés vers {target} à {_hms(clicked)} (départ prévu {_hms(depart_at)}) ; "
                     f"arrivée {gap:+.1f} s par rapport à l'heure voulue {_hms(arrive_at)}"
                     + (f" ; le jeu annonce {announced}" if announced else "") + ".", event=True, kind="launch")
        return {"status": "sent", "counts": counts, "sent_at": clicked, "travel_s": travel, "gap_s": round(gap, 1), "arrive_text": announced or "",
                "note": f"arrivée {gap:+.1f} s"}

    def _finish(self, armed: dict, note: str = "") -> str:
        current = self.store.state()["armed"]
        planets = current["planets"] if current else armed["planets"]
        sent = [p for p in planets if p["status"] == "sent"]
        summary = note or f"{len(sent)} planète(s) sur {len(planets)} envoyée(s)"
        self.store.set_state(armed=None, result={"at": time.time(), "target": armed["target"], "arrive_at": armed["arrive_at"],
                                                 "planets": planets, "summary": summary})
        for p in planets:
            if p["status"] and p["status"] != "sent":
                self.bot.log(f"Fonderie : « {p['name']} » non envoyée ({p.get('note', '')}).", "warn", event=True, kind="failure")
        self.bot.log(f"Fonderie : {summary}.", "info" if sent else "warn", event=True, kind="launch" if sent else "attention")
        return summary

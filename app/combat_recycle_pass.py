"""Recyclage après un combat : lit les Capteurs, repère les attaques (les vôtres, ou celles contre vous) et envoie les recycleurs X secondes
après l'heure du combat, sur le champ de débris (adresse de la cible, ou de la planète attaquée).

Les attaques groupées hors fonderie sont sélectionnées dans Opérations avec leur planète de départ. Le bot ne clique que « Lancer » de la page
Recyclage ; il ne rappelle ni n'annule jamais une flotte. Les recycleurs envoyés sont TOUS ceux de la planète choisie (planète de départ de
l'attaque, ou planète attaquée). Réutilise les gestes de la Fonderie (`FoundryPages`) : cible, quantités, « Lancer », constat du départ.
"""

from __future__ import annotations

import asyncio
import time

from .combat_groups import group_choices, overlaps, refresh_groups, schedule_group
from .combat_recycle import CombatRecycleError, CombatRecycleStore, clamp_all, combats_from_fleets, merge_jobs, recent_targets
from .fleets import build_fleet
from .foundry import clamp_to_stock
from .foundry_pages import FoundryPages
from .foundry_pass import _counts_text, _hms
from .planets import GameUiError, Interrupted

PREP_LEAD_SECONDS = 45.0  # le passage démarre 45 s avant l'heure de départ (planète choisie, cible et quantités prêtes)
DEBRIS_WAIT_SECONDS = 120.0  # le champ de débris n'existe pas toujours à la seconde du combat : on réessaie ce temps-là
LATE_LIMIT_SECONDS = 900.0  # passé ce délai après l'heure de départ, rien n'est plus envoyé
RETYPE_SECONDS = 5.0  # cible retapée toutes les 5 s tant que « Lancer » est grisé
RETRY_SECONDS = 30.0


class CombatRecyclePass(FoundryPages):
    """Passage « Recyclage après combat »."""

    feature_id = "combat_recycle"

    def __init__(self, bot, store: CombatRecycleStore) -> None:
        super().__init__(bot)
        self.store = store
        self.busy = ""  # lecture manuelle en cours, pour l'interface
        self.groups: list[dict] = []
        self._retry_at: float | None = None

    def enabled(self) -> bool:
        return bool(self.bot.scheduler.store.get(self.feature_id)["enabled"])

    # ------------------------------------------------------------------ planètes du joueur
    def own_planets(self) -> dict[str, str]:
        """{adresse: nom} des planètes du dernier scan (vide tant que le scan n'est pas fait)."""
        return {p["coords"]: p["name"] for p in self.bot.supervisor.scanned_planets if p.get("coords")}

    # ------------------------------------------------------------------ lecture des Capteurs
    async def _read_fleets(self) -> list[dict]:
        reader = self.bot.fleet
        cards = await reader.read_cards()
        now = time.time()
        fleets = [build_fleet(card, now) for card in cards]
        await reader.close_panel()
        return fleets

    async def _read_groups(self) -> str:
        self.groups = []
        cards = await self.read_operations()
        now = time.time()
        self.groups = group_choices(cards, now)
        jobs = self.store.state()["jobs"]
        refresh_groups(jobs, self.groups, self.store.get()["delay_s"], now)
        self.store.set_state(jobs=jobs)
        return f"{len(self.groups)} attaque(s) groupée(s) hors fonderie à venir dans Opérations."

    def program_group(self, choice_id: str, coords: str) -> str:
        source = self.own_planets().get(coords)
        if not source:
            raise CombatRecycleError(["Choisissez une planète de départ scannée."])
        if self.busy or self.bot.work.locked():
            raise CombatRecycleError(["Une opération est en cours. Réessayez dans un instant."])
        jobs = schedule_group(self.store.state()["jobs"], self.groups, choice_id, source, self.store.get()["delay_s"], time.time())
        self.store.set_state(jobs=jobs)
        job = jobs[-1]
        message = f"Recyclage groupé programmé depuis {source} vers {job['target']} à {_hms(job['depart_at'])}."
        self.bot.log(message, event=True, kind="launch")
        return message

    async def detect(self, source: str = "automatique") -> str:
        """Lit les Capteurs et met le suivi à jour. Lève GameUiError / Interrupted ; renvoie une phrase."""
        own = self.own_planets()
        if not own:
            raise GameUiError("planètes pas encore scannées (onglet Compte et univers › Scanner les planètes)")
        fleets = await self._read_fleets()
        if any(j["mode"] == "group" and j["combat_at"] > time.time() for j in self.store.pending()):
            await self._read_groups()
        now, settings, state = time.time(), self.store.get(), self.store.state()
        combats = combats_from_fleets(fleets, own, recent_targets(state["jobs"], now))
        groups = [j for j in state["jobs"] if j["mode"] == "group"]
        combats = [c for c in combats if not any(overlaps(c, j) for j in groups)]
        jobs, notes = merge_jobs(state["jobs"], combats, settings, now)
        pending = [j for j in jobs if not j["state"]]
        sentence = f"{len(fleets)} mouvement(s) lu(s), {len(combats)} combat(s) à venir, {len(pending)} recyclage(s) en attente"
        self.store.set_state(jobs=jobs, last_scan_at=now, scan_note=sentence)
        for note in notes:
            self.bot.log(f"Recyclage de combat ({source}) : {note}.", event=True, kind="launch")
        return sentence

    async def scan_now(self, groups: bool = False) -> str:
        """Bouton « Lire les Capteurs maintenant » : jamais en même temps qu'une fonctionnalité, jamais hors partie. Ne lève jamais."""
        if self.busy:
            return f"Une lecture est déjà en cours ({self.busy})."
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            return reason[0].upper() + reason[1:]
        self.busy = "lecture des attaques groupées" if groups else "lecture des Capteurs"
        try:
            async with self.bot.work:
                await self.bot.claim_bonus()
                return await self._read_groups() if groups else await self.detect("bouton")
        except (Interrupted, GameUiError) as exc:
            self.bot.log(f"Recyclage de combat : lecture impossible ({exc}).", "warn", event=True, kind="failure")
            return f"Lecture impossible : {exc}"
        finally:
            self.busy = ""

    # ------------------------------------------------------------------ passage
    def _scan_due(self) -> float:
        last = self.store.state()["last_scan_at"]
        return (last or 0) + self.store.get()["scan_minutes"] * 60

    def next_due(self) -> float | None:
        """Prochain passage utile : préparation du prochain départ, relance prévue ou prochaine lecture des Capteurs."""
        due = [self._scan_due()]
        if self._retry_at:
            due.append(self._retry_at)
        pending = self.store.pending()
        if pending:
            due.append(pending[0]["depart_at"] - PREP_LEAD_SECONDS)
        return min(due)

    async def run_pass(self) -> str:
        now, parts = time.time(), []
        try:
            if now >= self._scan_due() or not self.store.state()["last_scan_at"]:
                parts.append(await self.detect())
            self._retry_at = None
            parts.extend(await self._send_due())
        except Interrupted as exc:
            self._retry_at = time.time() + RETRY_SECONDS
            return " ; ".join([*parts, f"interrompu ({exc}), nouvel essai dans {int(RETRY_SECONDS)} s"])
        except GameUiError as exc:
            self.bot.log(f"Recyclage de combat : {exc}.", "warn", event=True, kind="failure")
            self._retry_at = time.time() + RETRY_SECONDS
            return " ; ".join([*parts, f"arrêté ({exc})"])
        return " ; ".join(parts) or "rien à faire"

    async def _send_due(self) -> list[str]:
        now = time.time()
        # Une attaque choisie peut avoir été décalée ou annulée depuis le dernier relevé.
        if any(j["mode"] == "group" and j["depart_at"] - PREP_LEAD_SECONDS <= now < j["combat_at"]
               and now - j["seen_at"] > 10 for j in self.store.pending()):
            await self._read_groups()
        out: list[str] = []
        for job in self.store.pending():
            now = time.time()
            if now > job["depart_at"] + LATE_LIMIT_SECONDS:
                self._close(job, "skipped", "trop tard : l'heure de départ est dépassée de plus de 15 min")
            elif now >= job["depart_at"] - PREP_LEAD_SECONDS:
                await self._send(job)
            else:
                continue
            out.append(self._summary(job["id"]))
        return out

    def _summary(self, job_id: str) -> str:
        job = next(j for j in self.store.state()["jobs"] if j["id"] == job_id)
        return f"{job['source']} → {job['target']} : {job['state'] or 'en attente'} ({job['note']})".replace(" ()", "")

    def _close(self, job: dict, state: str, note: str, **more) -> None:
        self.store.update_job(job["id"], state=state, note=note, **more)
        sent = state == "sent"
        self.bot.log(f"Recyclage de combat : {job['source']} → {job['target']} : {note}.", "info" if sent else "warn", event=True,
                     kind="launch" if sent else "attention")

    # ------------------------------------------------------------------ envoi
    async def _send(self, job: dict) -> None:
        """Prépare la planète (cible, tous ses recycleurs), attend l'heure, clique « Lancer » quand le jeu accepte le champ de débris."""
        try:
            await self.bot.claim_bonus()
            stock = await self.stock_of(job["source"])
            counts = clamp_to_stock(clamp_all(stock), stock)
            if not counts:
                return self._close(job, "skipped", f"aucun recycleur sur « {job['source']} »")
            await self.fill_target(job["target"])
            requested = _counts_text(counts)
            counts = {unit: n for unit, n in (await self.set_counts(counts)).items() if n > 0}
            if not counts:
                return self._close(job, "failed", f"aucune quantité retenue par le jeu pour {requested}")
            if job["depart_at"] - time.time() > 0.5:
                await self.arm_launch()
            await self._wait_until(job["depart_at"])
            await self._launch(job, stock, counts)
        except GameUiError as exc:
            self._close(job, "failed", str(exc))

    async def _wait_until(self, moment: float) -> None:
        """Attend l'heure voulue par pas d'une seconde (le contrôle manuel ou l'arrêt du bot interrompent l'attente)."""
        while (left := moment - time.time()) > 0:
            await self._guard()
            await asyncio.sleep(min(left, 1.0))

    async def _launch(self, job: dict, stock: dict, counts: dict) -> None:
        deadline, last_typed = time.time() + DEBRIS_WAIT_SECONDS, 0.0  # 0 : cible retapée tout de suite si « Lancer » est grisé
        while not await self.is_ready():
            if time.time() >= deadline:
                reason = await self.blocked_reason()
                return self._close(job, "failed", f"pas de champ de débris accepté par le jeu en {int(DEBRIS_WAIT_SECONDS)} s ({reason})")
            if time.time() - last_typed >= RETYPE_SECONDS:
                await self.fill_target(job["target"])
                last_typed = time.time()
            await asyncio.sleep(0.3)
        if not any(j["id"] == job["id"] for j in self.store.pending()):
            return
        clicked = time.time()
        await self.click_launch()
        if not await self.confirm_sent(stock, counts):
            return self._close(job, "failed", f"départ non confirmé après le clic — envoi {_counts_text(counts)}, stock initial {_counts_text(stock)}, aucune baisse constatée")
        note = f"{_counts_text(counts)} envoyés à {_hms(clicked)} (combat à {_hms(job['combat_at'])}, {clicked - job['combat_at']:+.0f} s)"
        self._close(job, "sent", note, counts=counts, sent_at=clicked)

"""Passage « Alerte d'attaque » : lit les Capteurs et signale les attaques entrantes dans le salon Discord.

Fleet Save, si actif, peut évacuer les vaisseaux dès cette lecture.
"""

from __future__ import annotations

import time

from .attacks import AlertMemory, alert_text, incoming_attacks
from .diagnostics import technical_error
from .fleets import build_fleet
from .planets import GameUiError, Interrupted


class AttackAlertPass:
    feature_id = "attack_alerts"

    def __init__(self, bot) -> None:
        self.bot = bot
        self.memory = AlertMemory()

    def _own_coords(self) -> set[str]:
        return {p["coords"] for p in self.bot.supervisor.scanned_planets if p.get("coords")}

    async def _read(self) -> list[dict]:
        """Mouvements affichés par les Capteurs, panneau refermé après la lecture."""
        reader = self.bot.fleet
        cards = await reader.read_cards()
        now = time.time()
        fleets = [build_fleet(card, now) for card in cards]
        await reader.close_panel()
        return fleets

    async def run_pass(self) -> str:
        try:
            fleets = await self._read()
        except Interrupted as exc:
            return f"interrompu ({exc})"
        except GameUiError as exc:
            self.bot.log(f"Alerte d'attaque : lecture des Capteurs impossible ({exc}).", "warn", event=True, kind="failure")
            return f"arrêté ({exc})"
        attacks = incoming_attacks(fleets, self._own_coords())
        if attacks and self.bot.fleet_save.active():
            await self.bot.fleet_save.run_pass(attacks=attacks, movements=fleets)
        self.memory.forget_over()
        fresh = [a for a in attacks if self.memory.is_new(a)]
        if not fresh:
            return f"{len(attacks)} attaque(s) entrante(s), déjà signalée(s)" if attacks else "aucune attaque entrante"
        return await self._alert(fresh)

    async def _alert(self, fresh: list[dict]) -> str:
        sink = self.bot.on_alert
        sent = 0
        reasons: set[str] = set()
        for attack in fresh:
            try:
                ok = await sink(alert_text(attack)) if sink else None
                if ok is None:
                    reasons.add("envoi Discord non configuré")
                elif not ok:
                    reasons.add("envoi non confirmé par Discord, vérifiez la connexion, le salon et le droit d’y écrire")
            except Exception as exc:  # noqa: BLE001 - un envoi raté ne doit pas faire échouer le passage
                reasons.add(technical_error(exc, "envoi Discord"))
                ok = False
            if ok:
                self.memory.remember(attack)
                sent += 1
        note = f"{len(fresh)} attaque(s) entrante(s), {sent} signalée(s) par Discord"
        if sent < len(fresh):
            self.bot.log(f"{note} : {', '.join(sorted(reasons))}, nouvel essai au prochain passage.", "warn", event=True)
        else:
            self.bot.log(f"Alerte d'attaque : {note}.", event=True)
        return note

"""Quota quotidien des explorations : une fois atteint, le bot ne relance plus d'exploration pour le reste de la journée.

Le jeu limite les explorations par jour (compteur « Explorations quotidiennes », ex. 46 / 46). Quand le quota est atteint, le bot
fait UN seul passage de sécurité (pour s'assurer que le compteur est bien plein), puis il n'ouvre plus le jeu pour les
explorations jusqu'au lendemain (date française). Le lendemain, il repart normalement : boucle du joueur et planning.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .planning import TIMEZONE, local_date

QUOTA_CHECKS = 2  # constats « quota atteint » de la journée : le premier, puis le passage de sécurité


class QuotaGuard:
    """Greffon de `ExplorationPass` : mémoire du quota atteint (par jour, en mémoire seulement)."""

    _quota_day = ""  # jour (date française) des constats ci-dessous
    _quota_checks = 0  # constats « quota atteint » ce jour-là

    def quota_blocked(self) -> bool:
        """Vrai si le quota du jour a été constaté, puis revérifié une fois : plus aucune exploration avant demain."""
        return self._quota_day == local_date() and self._quota_checks >= QUOTA_CHECKS

    def note_quota(self, reached: bool) -> str:
        """Enregistre le résultat d'un passage et renvoie la phrase à écrire au journal ("" si rien à dire).
        `reached` : le quota du jour était atteint à la fin du passage. Sinon (quota non atteint, nouveau jour), on repart de zéro."""
        today = local_date()
        if not reached:
            self._quota_day, self._quota_checks = today, 0
            return ""
        if self._quota_day != today:
            self._quota_day, self._quota_checks = today, 0
        self._quota_checks += 1
        if self._quota_checks >= QUOTA_CHECKS:
            return "Exploration : quota quotidien atteint (confirmé au passage de sécurité) ; plus aucune exploration aujourd'hui, reprise demain."
        return "Exploration : quota quotidien atteint ; un seul passage de sécurité suivra, puis plus aucune exploration aujourd'hui."

    @staticmethod
    def tomorrow() -> float:
        """Début du lendemain (minuit, heure française), en secondes depuis l'epoch."""
        now = datetime.now(TIMEZONE)
        return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()

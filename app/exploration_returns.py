"""Minuteur des explorations : le bot lit l'heure de retour de chaque exploration en cours et repasse au plus proche retour.

« Missions en cours » (Opérations › Exploration) liste une carte par exploration active, avec le temps restant : une exploration
en retard garde la fin que le jeu affiche, et le passage suivant la relit. Sans lecture sûre (autant de cartes que « Explorations
actives »), le minuteur du joueur (minimum / maximum) reste le contrôle.
"""

from __future__ import annotations

import time

from .planets import GameUiError


class ReturnsTimer:
    """Greffon de `ExplorationPass` : retours d'exploration lus dans « Missions en cours »."""

    _returns: tuple[float, ...] | list[float] = ()  # fins (epoch) des explorations en cours (retards compris)
    _certain = False  # vrai si la dernière lecture des retours est sûre

    def next_due(self) -> float | None:
        """Heure (epoch) du plus proche retour d'exploration : une place se libère. None : rien de connu (minuteur du joueur)."""
        now = time.time()
        coming = [t for t in self._returns if t > now]
        return min(coming) if coming else None

    def needs_loop(self) -> bool:
        """Vrai si le bot ne peut pas se fier aux retours (lecture douteuse, planète sautée, quota du jour atteint…) :
        le minuteur du joueur sert alors de contrôle."""
        return not self._certain

    async def _track_returns(self, method: str) -> bool:
        """Relève les retours des explorations en cours dans « Missions en cours ». Une exploration en retard garde la fin que
        le jeu affiche : le passage suivant la relit. Vrai si la lecture est sûre (autant de cartes que « Explorations actives »)."""
        from .excavator import MISSIONS_JS, stable_read, wait_missions_loaded  # import tardif : excavator dérive d'explorer, qui importe ce module
        try:
            try:
                active = (await self._counters())["active"][0]
            except GameUiError:
                await self._open_operations(method)
                active = (await self._counters())["active"][0]
            if active == 0:
                self._returns = []
                return True
            await wait_missions_loaded(self.page)

            async def read():
                return await self.page.evaluate(MISSIONS_JS, "Exploration")

            missions, consistent = await stable_read(read, lambda cards: len(cards) == active)
        except GameUiError:
            return False
        now = time.time()
        self._returns = [now + m["left"] for m in missions if m.get("left") is not None]
        return consistent and bool(missions) and len(self._returns) == len(missions)

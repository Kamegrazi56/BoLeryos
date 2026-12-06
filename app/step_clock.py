"""Chronomètre par étape (GRAZI-176) : note combien de temps prend chaque étape d'une action du bot, pour savoir où le temps se perd.

Aucune donnée du jeu n'est gardée : seulement des noms d'étapes et des durées en secondes."""

from __future__ import annotations

import time


class StepClock:
    """Chaque `lap(nom)` note le temps écoulé depuis le `lap` précédent (ou depuis la création) et l'ajoute à l'étape `nom`."""

    def __init__(self) -> None:
        self._last = time.monotonic()
        self._start = self._last
        self._steps: dict[str, float] = {}

    def lap(self, name: str) -> None:
        now = time.monotonic()
        self._steps[name] = self._steps.get(name, 0.0) + (now - self._last)
        self._last = now

    @property
    def total(self) -> float:
        return self._last - self._start

    def summary(self) -> str:
        """« recherche 3.2 s · ligne 0.4 s · total 51.0 s » : les étapes dans l'ordre où elles ont eu lieu."""
        parts = [f"{name} {seconds:.1f} s" for name, seconds in self._steps.items()]
        return " · ".join(parts + [f"total {self.total:.1f} s"])


def lap(clock: StepClock | None, name: str) -> None:
    """`clock.lap(name)` quand un chronomètre est donné ; sinon rien (les appels des autres fonctionnalités ne changent pas)."""
    if clock is not None:
        clock.lap(name)

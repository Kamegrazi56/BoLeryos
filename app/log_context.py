"""Fonctionnalité en cours d'exécution, pour étiqueter les lignes du journal.

Le passage d'une fonctionnalité s'exécute dans une seule tâche asynchrone : une variable de contexte suffit pour que
chaque `bot.log(...)` écrit pendant ce passage porte l'identifiant de la fonctionnalité, sans modifier les appels."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_CURRENT: ContextVar[str] = ContextVar("boleryos_feature", default="")


_FAILURES: ContextVar[list[str] | None] = ContextVar("boleryos_failures", default=None)


def record_failure(message: str) -> None:
    failures = _FAILURES.get()
    if failures is not None and message not in failures:
        failures.append(message)


def current() -> str:
    """Identifiant de la fonctionnalité en cours (chaîne vide : message général)."""
    return _CURRENT.get()


@contextmanager
def for_feature(feature_id: str) -> Iterator[list[str]]:
    """Isole les échecs par instance et par essai, y compris les échecs partiels."""
    token = _CURRENT.set(feature_id)
    failures: list[str] = []
    previous = _FAILURES.set(failures)
    try:
        yield failures
    finally:
        _FAILURES.reset(previous)
        _CURRENT.reset(token)

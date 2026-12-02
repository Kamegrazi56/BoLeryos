"""Fonctionnalité en cours d'exécution, pour étiqueter les lignes du journal.

Le passage d'une fonctionnalité s'exécute dans une seule tâche asynchrone : une variable de contexte suffit pour que
chaque `bot.log(...)` écrit pendant ce passage porte l'identifiant de la fonctionnalité, sans modifier les appels."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_CURRENT: ContextVar[str] = ContextVar("boleryos_feature", default="")


def current() -> str:
    """Identifiant de la fonctionnalité en cours (chaîne vide : message général)."""
    return _CURRENT.get()


@contextmanager
def for_feature(feature_id: str) -> Iterator[None]:
    token = _CURRENT.set(feature_id)
    try:
        yield
    finally:
        _CURRENT.reset(token)

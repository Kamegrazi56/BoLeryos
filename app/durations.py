"""Durées affichées par le jeu (« 15h 36m », « 3m 10s », « 5.00s »)."""

from __future__ import annotations

import re

_DURATION_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(j|d|h|m|s)")
_DURATION_UNITS = {"j": 86400.0, "d": 86400.0, "h": 3600.0, "m": 60.0, "s": 1.0}


def parse_duration(text: str) -> float | None:
    """« 15h 36m » → 56160.0 ; « 3m 10s » → 190.0 ; « 5.00s » → 5.0. None si illisible."""
    parts = _DURATION_RE.findall((text or "").lower())
    if not parts:
        return None
    return sum(float(n.replace(",", ".")) * _DURATION_UNITS[u] for n, u in parts)

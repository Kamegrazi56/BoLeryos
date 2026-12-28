"""Départs réservés par chantier, y compris les clics dont le résultat est incertain."""

from collections import Counter
import json
from pathlib import Path
import time

from .planets import GameUiError


class Trips:
    def __init__(self, data_dir: str | None) -> None:
        self.path = Path(data_dir) / "transport-trips.json" if data_dir else None
        self.counts: dict[str, Counter[str]] = {}
        self.returns: dict[str, dict[str, float]] = {}
        self.bookings: dict[str, tuple[str, int]] = {}
        self.arrivals: dict[str, float] = {}
        self.unreadable = False
        if self.path and self.path.exists():
            try:
                self._load(json.loads(self.path.read_text(encoding="utf8")))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self.unreadable = True
                self.bookings.clear()
                self.arrivals.clear()
                self.counts.clear()
                self.returns.clear()

    def _load(self, rows: dict) -> None:
        for target, row in rows.items():
            building, level = row["objective"]
            if not isinstance(building, str) or type(level) is not int:
                raise ValueError("Chantier illisible")
            counts = row["counts"]
            if not counts or any(type(n) is not int or n < 1 for n in counts.values()):
                raise ValueError("Compteur illisible")
            self.bookings[target] = (building, level)
            self.arrivals[target] = float(row["arrival"])
            self.counts[target] = Counter(counts)
            self.returns[target] = {name: float(row["returns"][name]) for name in counts}

    def save(self) -> None:
        if not self.path or self.unreadable:
            return
        rows = {name: {"objective": objective, "counts": self.counts[name],
                       "arrival": self.arrivals[name], "returns": self.returns[name]}
                for name, objective in self.bookings.items()}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf8")
        tmp.replace(self.path)

    def remaining(self, target: str, donor: str, limit: int) -> int:
        if self.unreadable:
            raise GameUiError("compteurs de voyages illisibles, départ suspendu")
        return max(0, limit - self.counts.get(target, Counter())[donor])

    def returning(self, target: str, donor: str) -> bool:
        return self.returns.get(target, {}).get(donor, 0) > time.time()

    def reserve(self, target: str, donor: str, objective: tuple[str, int], wait: float, travel: float) -> None:
        now = time.time()
        self.bookings[target] = objective
        self.arrivals[target] = max(self.arrivals.get(target, 0), now + wait)
        self.counts.setdefault(target, Counter())[donor] += 1
        self.returns.setdefault(target, {})[donor] = now + wait + travel
        try:
            self.save()
        except OSError as exc:
            self.unreadable = True
            raise GameUiError("sauvegarde des voyages impossible, départ suspendu") from exc

    def release(self, target: str) -> None:
        self.bookings.pop(target, None)
        self.arrivals.pop(target, None)
        self.counts.pop(target, None)
        self.returns.pop(target, None)
        self.save()

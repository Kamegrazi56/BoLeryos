"""Dernier relevé du calculateur d’équipage de l’instance."""

import json
from pathlib import Path

from .quest_seen import write_json


class CrewReport:
    def __init__(self, data_dir: str | None) -> None:
        self.path = Path(data_dir) / "crew_models.json" if data_dir else None
        self.models: list[dict] | None = None

    def read(self) -> list[dict] | None:
        if self.path is None:
            return self.models
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def save(self, models: list[dict]) -> None:
        if self.path is None:
            self.models = models
            return
        if write_json(self.path, models):
            raise OSError("Impossible d’enregistrer le relevé d’équipage.")

"""État ON/OFF du bot d'une instance, gardé dans son dossier de données (GRAZI-74).

Sert à une seule chose : au redémarrage du conteneur, remettre chaque instance dans l'état où elle était.
Seuls les ordres du joueur (ON, OFF, pause, arrêt d'instance) l'écrivent ; l'arrêt de l'application, lui, n'écrit rien :
sinon le bot aurait toujours l'air « OFF » au moment de relire le fichier.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

FILE_NAME = "bot_state.json"


class BotState:
    def __init__(self, data_dir: str | None) -> None:
        self._path = Path(data_dir) / FILE_NAME if data_dir and os.path.isdir(data_dir) else None

    def was_on(self) -> bool:
        """Vrai si le dernier ordre enregistré était « ON ». Fichier absent ou illisible : OFF (le choix le plus sûr)."""
        if self._path is None:
            return False
        try:
            saved = json.loads(self._path.read_text(encoding="utf8"))
        except (OSError, ValueError):
            return False
        return isinstance(saved, dict) and saved.get("on") is True

    def remember(self, on: bool) -> None:
        if self._path is None or self.was_on() == on and self._path.exists():
            return
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".bot-state-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"on": on}, f)
            os.replace(tmp, self._path)
        except OSError:
            pass  # facultatif : le bot repartira simplement sur OFF

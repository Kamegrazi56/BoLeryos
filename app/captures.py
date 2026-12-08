"""Captures d'écran automatiques lors d'un avertissement ou d'une erreur du bot (GRAZI-211).

Pourquoi : le journal dit « la page Galaxie ne s'affiche pas » mais pas ce que le jeu affichait à ce moment-là. Une image prise
à l'instant de l'erreur permet de comprendre après coup (fenêtre ouverte, page vide, message du jeu…).

Règles :
  - une image JPEG et un petit fichier texte (heure, message, page) par capture, dans `<données>/captures` ;
  - jamais deux captures à moins de MIN_INTERVAL secondes d'écart, et les MAX_CAPTURES plus récentes seulement ;
  - jamais hors d'une partie : sur l'écran de connexion, l'identifiant saisi serait visible sur l'image ;
  - une capture qui échoue ne gêne jamais le bot (le journal garde le message d'origine).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime

from .planning import TIMEZONE

MAX_CAPTURES = 60
MIN_INTERVAL = 8.0  # secondes entre deux captures : une rafale d'avertissements ne remplit pas le disque
JPEG_QUALITY = 70
SHOT_TIMEOUT_MS = 5_000
LEVELS = ("warn", "error")  # niveaux du journal qui déclenchent une capture
NAME_RE = re.compile(r"^\d{8}-\d{6}-\d{2}\.jpg$")
FOLDER = "captures"
MAX_MESSAGE = 400


class ErrorCaptures:
    def __init__(self, data_dir: str | None) -> None:
        self._dir = os.path.join(data_dir, FOLDER) if data_dir else None
        self._last = 0.0
        self._busy = False
        self._counter = 0

    @property
    def enabled(self) -> bool:
        return self._dir is not None

    def wanted(self, level: str, page_url: str) -> bool:
        """Faut-il capturer maintenant ? Oui pour un avertissement ou une erreur, dans une partie, hors délai de repos."""
        if not self.enabled or self._busy or level not in LEVELS:
            return False
        if "/game/" not in page_url:
            return False
        return time.monotonic() - self._last >= MIN_INTERVAL

    async def take(self, page, entry: dict, page_label: str) -> str | None:
        """Prend la capture de la page et la range ; renvoie son nom, ou None si elle n'a pas pu être faite."""
        if self._dir is None or self._busy:
            return None
        self._busy = True
        try:
            data = await page.screenshot(type="jpeg", quality=JPEG_QUALITY, timeout=SHOT_TIMEOUT_MS)
            name = self._next_name()
            meta = {"ts": entry["ts"], "level": entry["level"], "msg": str(entry["msg"])[:MAX_MESSAGE],
                    "feature": entry.get("feature") or "", "page": page_label}
            await asyncio.to_thread(self._write, name, data, meta)
            self._last = time.monotonic()
            return name
        except Exception:  # noqa: BLE001 - page fermée, navigation en cours, disque plein : le journal reste la référence
            return None
        finally:
            self._busy = False

    def _next_name(self) -> str:
        self._counter = (self._counter + 1) % 100
        return f"{datetime.now(TIMEZONE).strftime('%Y%m%d-%H%M%S')}-{self._counter:02d}.jpg"

    def _write(self, name: str, data: bytes, meta: dict) -> None:
        assert self._dir is not None
        os.makedirs(self._dir, exist_ok=True)
        base = os.path.join(self._dir, name)
        with open(base, "wb") as f:
            f.write(data)
        with open(base[:-4] + ".json", "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False)
        self._prune()

    def _names(self) -> list[str]:
        if self._dir is None or not os.path.isdir(self._dir):
            return []
        return sorted((n for n in os.listdir(self._dir) if NAME_RE.match(n)), reverse=True)

    def _prune(self) -> None:
        """Ne garde que les MAX_CAPTURES plus récentes."""
        for name in self._names()[MAX_CAPTURES:]:
            self._remove(name)

    def _remove(self, name: str) -> None:
        assert self._dir is not None
        for suffix in (".jpg", ".json"):
            try:
                os.remove(os.path.join(self._dir, name[:-4] + suffix))
            except FileNotFoundError:
                pass

    def entries(self) -> list[dict]:
        """Captures gardées, la plus récente d'abord : nom du fichier, heure, niveau, message, fonctionnalité et page."""
        out: list[dict] = []
        for name in self._names():
            meta: dict = {}
            try:
                with open(os.path.join(self._dir or "", name[:-4] + ".json"), encoding="utf-8") as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                pass
            out.append({"name": name, "ts": meta.get("ts", ""), "level": meta.get("level", ""), "msg": meta.get("msg", ""),
                        "feature": meta.get("feature", ""), "page": meta.get("page", "")})
        return out

    def path(self, name: str) -> str | None:
        """Chemin de l'image `name`, seulement si le nom est bien celui d'une capture (jamais un chemin libre)."""
        if self._dir is None or not NAME_RE.match(name):
            return None
        full = os.path.join(self._dir, name)
        return full if os.path.isfile(full) else None

    def clear(self) -> int:
        names = self._names()
        for name in names:
            self._remove(name)
        return len(names)

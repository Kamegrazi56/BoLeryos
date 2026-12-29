"""Points du compte et du premier du classement général, réunis dans le même relevé quotidien.

Page relevée sur le vrai jeu (Asterion, 2026-12-13) : le panneau de gauche (`aside.overview-panel`) affiche deux cartes
« Points » puis « Classement » ; chaque carte est un `div` qui contient le libellé (petit texte) suivi, juste après, de sa
valeur (« Classement » vaut « 31 / 886 » : rang / nombre de joueurs). Le bot lit cette page sans rien cliquer.

L'historique garde, pour chaque jour (heure française), le DERNIER relevé de la journée : c'est la courbe « jour par jour »
de l'Accueil. Il est écrit dans `<data_dir>/account_points.json`, par instance (donc par univers).
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import planning
from .planets import GameUiError, Interrupted

FILE_NAME = "account_points.json"
MAX_DAYS = 730  # deux ans de courbe : de quoi rester léger sur le disque
READ_ATTEMPTS = 40  # la carte arrive un instant après le chargement de la page
READ_POLL_SECONDS = 0.25

# Valeur écrite juste après le libellé, dans le panneau « Vue d'ensemble ». Aucun champ n'est lu, aucun clic n'est fait.
READ_OVERVIEW_JS = r"""
() => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const panel = document.querySelector('aside.overview-panel') || document.querySelector('main');
  if (!panel) return null;
  const after = (label) => {
    const el = [...panel.querySelectorAll('*')].find((x) => x.children.length === 0 && text(x) === label);
    return el && el.nextElementSibling ? text(el.nextElementSibling) : null;
  };
  return { points: after('Points'), rank: after('Classement') };
}
"""

# Le classement s'ouvre parfois à la page du joueur. Seul le rang 1 du général nous intéresse.
READ_LEADER_JS = r"""
() => {
  const players = document.querySelector('.ranking-players');
  if (!players) return null;
  const selected = [...players.querySelectorAll('.ranking-toolbar [role="tab"][aria-selected="true"]')]
    .map(tab => tab.textContent.trim());
  if (!selected.includes('Joueurs') || !selected.includes('Général')) return null;
  const current = players.querySelector('nav button[aria-current="page"]');
  if (current && current.getAttribute('aria-label') !== 'Page 1') return { changePage: true };
  const rank = players.querySelector('tbody td.ranking-rank[data-rank="1"]');
  if (!rank) return null;
  const headers = [...rank.closest('table').querySelectorAll('thead th')];
  const index = headers.findIndex(th => th.textContent.trim() === 'Puissance');
  const score = rank.closest('tr').cells[index];
  return score ? { points: score.textContent.trim() } : null;
}
"""

_RANK_RE = re.compile(r"^(\d[\d\s.,]*?)(?:\s*/\s*(\d[\d\s.,]*))?$")  # « 31 / 886 » (Asterion) ou « 16 » seul (Kael)


def parse_number(text: str | None) -> int | None:
    """« 981 686 996 » (espaces fines ou insécables) → 981686996 ; None si ce n'est pas un entier."""
    digits = re.sub(r"[\s.,]", "", text or "")
    return int(digits) if digits.isdigit() else None


def parse_rank(text: str | None) -> tuple[int, int | None] | None:
    """« 31 / 886 » → (31, 886) ; « 16 » → (16, None) (Kael n'affiche que le rang) ; None si le texte n'a aucune de ces formes."""
    found = _RANK_RE.match(" ".join((text or "").split()))
    if not found:
        return None
    rank, players = parse_number(found.group(1)), parse_number(found.group(2))
    if not rank or (found.group(2) is not None and not players):
        return None
    return rank, players


def parse_overview(raw: dict | None) -> dict:
    """{"points": int, "rank": int | None, "players": int | None} d'après la lecture de la page.
    Lève GameUiError si les points manquent (page pas affichée, ou libellé changé) : le classement seul ne suffit pas."""
    if not raw:
        raise GameUiError("panneau « Vue d'ensemble » introuvable")
    points = parse_number(raw.get("points"))
    if points is None:
        raise GameUiError("points du compte illisibles dans la « Vue d'ensemble »")
    rank = parse_rank(raw.get("rank"))
    return {"points": points, "rank": rank[0] if rank else None, "players": rank[1] if rank else None}


def day_of(moment: float) -> str:
    """Jour (AAAA-MM-JJ) d'un instant, à l'heure française comme le reste du bot."""
    return datetime.fromtimestamp(moment, planning.TIMEZONE).strftime("%Y-%m-%d")


def _int_or_none(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _leader_points(reading: dict) -> int | None:
    """Un classement en retard sur le compte ne doit pas créer un écart négatif."""
    leader = _int_or_none(reading.get("leader_points"))
    return leader if leader is not None and leader >= reading["points"] else None


def _clean_day(item) -> dict | None:
    """Un jour valide du fichier (date, points, classement facultatif) ; tout le reste est écarté."""
    if not isinstance(item, dict) or not isinstance(item.get("date"), str) or _int_or_none(item.get("points")) is None:
        return None
    read_at = item.get("read_at")
    return {"date": item["date"], "points": item["points"], "leader_points": _leader_points(item),
            "rank": _int_or_none(item.get("rank")),
            "players": _int_or_none(item.get("players")), "read_at": read_at if isinstance(read_at, (int, float)) else None}


class PointsStore:
    """Historique des points, un relevé par jour, gardé sur disque (il survit au redémarrage du conteneur)."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._days: list[dict] = []
        self._error = ""
        if self._path is not None and self._path.exists():
            try:
                saved = json.loads(self._path.read_text(encoding="utf8"))
                days = (saved.get("days") if isinstance(saved, dict) else None) or []
                self._days = sorted(filter(None, (_clean_day(d) for d in days)), key=lambda d: d["date"])[-MAX_DAYS:]
            except (OSError, ValueError):
                self._days = []  # fichier illisible : historique vide, il se reconstruit aux prochains relevés

    @property
    def persistent(self) -> bool:
        return self._path is not None

    def get(self) -> dict:
        """Les jours du plus ancien au plus récent, le dernier relevé et l'erreur éventuelle."""
        days = copy.deepcopy(self._days)
        return {"days": days, "last": days[-1] if days else None, "error": self._error}

    def last_day(self) -> str | None:
        return self._days[-1]["date"] if self._days else None

    def record(self, reading: dict, now: float | None = None) -> dict:
        """Enregistre le relevé du jour (remplace celui déjà pris le même jour) et rend l'entrée gardée."""
        moment = time.time() if now is None else now
        entry = {"date": day_of(moment), **reading, "leader_points": _leader_points(reading), "read_at": moment}
        self._days = [d for d in self._days if d["date"] != entry["date"]] + [entry]
        self._days = sorted(self._days, key=lambda d: d["date"])[-MAX_DAYS:]
        self._error = ""
        self._save()
        return dict(entry)

    def set_error(self, message: str) -> None:
        """Le relevé a échoué : l'historique d'avant reste affiché, avec la raison."""
        self._error = message

    def _save(self) -> None:
        if not self._path:
            return
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".account-points-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"days": self._days}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            # l'enregistrement est facultatif : le bot continue en mémoire


class PointsReader:
    """Lit la vue d'ensemble puis le classement du même univers, sans action de jeu."""

    def __init__(self, bot, store: PointsStore) -> None:
        self.bot = bot
        self.store = store
        self.reading = False

    def due_today(self) -> bool:
        """Vrai si aucun relevé n'a encore été pris aujourd'hui (la courbe veut un point par jour)."""
        return self.store.last_day() != day_of(time.time())

    def _game_root(self) -> str:
        page = self.bot._page
        if page is None or page.is_closed():
            raise GameUiError("le navigateur n'est pas disponible")
        reason = self.bot.supervisor.game_blocker()
        if reason:
            raise Interrupted(reason)
        host, universe = page.url.split("/game/", 1)
        return f"{host}/game/{universe.split('/')[0]}"

    async def _read_overview(self, root: str) -> dict:
        page = self.bot._page
        await page.goto(f"{root}/overview", wait_until="domcontentloaded", timeout=30_000)
        problem = "panneau absent"
        for _ in range(READ_ATTEMPTS):
            if not page.url.startswith(f"{root}/"):
                raise GameUiError("la vue d'ensemble ne correspond pas à l'univers demandé")
            try:
                return parse_overview(await page.evaluate(READ_OVERVIEW_JS))
            except GameUiError as exc:
                problem = str(exc)
            await asyncio.sleep(READ_POLL_SECONDS)
        raise GameUiError(f"la « Vue d'ensemble » ne montre pas les points ({problem})")

    async def _read_leader(self, root: str) -> int | None:
        page = self.bot._page
        if self.bot.supervisor.game_blocker() or not page.url.startswith(f"{root}/"):
            return None
        await page.goto(f"{root}/ranking", wait_until="domcontentloaded", timeout=30_000)
        changed_page = False
        for _ in range(READ_ATTEMPTS):
            if self.bot.supervisor.game_blocker() or not page.url.startswith(f"{root}/ranking"):
                return None
            result = await page.evaluate(READ_LEADER_JS)
            if result and result.get("changePage") and not changed_page:
                # La lecture peut rendre la main après le passage en contrôle manuel.
                if self.bot.supervisor.game_blocker():
                    return None
                first = page.locator('.ranking-players nav button[aria-label="Page 1"]').first
                await first.click(timeout=2500)
                changed_page = True
            elif result and result.get("points"):
                value = result["points"]
                if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:[\s.,][0-9]{3})+", value):
                    return parse_number(value)
            await asyncio.sleep(READ_POLL_SECONDS)
        return None

    async def update(self, source: str) -> dict | None:
        """Lit et enregistre ; rend le relevé, ou None si la lecture a échoué (la raison est gardée et journalisée).
        L'appelant tient `bot.work`. Seule une interruption (contrôle manuel…) remonte."""
        try:
            root = self._game_root()
            reading = await self._read_overview(root)
        except Interrupted:
            raise
        except Exception as exc:  # noqa: BLE001 - GameUiError, mais aussi erreur de navigation : jamais fatal
            reason = str(exc) or type(exc).__name__
            self.store.set_error(f"Relevé impossible : {reason}")
            self.bot.log(f"Points du compte : relevé impossible ({reason}).", "warn", event=True)
            return None
        moment = time.time()
        try:
            reading["leader_points"] = reading["points"] if reading["rank"] == 1 else await self._read_leader(root)
        except Exception:  # noqa: BLE001 - une indisponibilité du classement ne doit pas faire perdre le relevé du compte
            reading["leader_points"] = None
        entry = self.store.record(reading, now=moment)
        rank = (f", classement {entry['rank']}" + (f" / {entry['players']}" if entry["players"] else "")) if entry["rank"] else ""
        leader = entry["leader_points"]
        comparison = f"Premier du général à {leader:,} points." if leader is not None else "Points du premier indisponibles."
        points = f"{entry['points']:,}".replace(",", " ")
        message = f"Points du compte relevés ({source}) : {points}{rank}. " + comparison.replace(",", " ")
        self.bot.log(message, "info" if leader is not None else "warn", event=True)
        return entry

    async def refresh(self, source: str) -> dict:
        """Relevé à la demande ou au démarrage. Ne lève jamais : l'échec est dans `error` de l'historique."""
        if self.reading:
            return self.store.get()
        busy = "une fonctionnalité est en cours, réessayez dans un instant" if self.bot.work.locked() else None
        reason = self.bot.supervisor.game_blocker() or busy
        if reason:
            self.store.set_error(reason[0].upper() + reason[1:])
            return self.store.get()
        self.reading = True
        try:
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                await self.update(source)
        except Interrupted as exc:
            self.store.set_error(f"Relevé impossible : {exc}")
        finally:
            self.reading = False
        return self.store.get()


"""Recyclage après un combat (attaque que le joueur lance seul, ou attaque subie) : réglages, détection dans les Capteurs, suivi des envois.

Ce que dit le jeu (textes du jeu, relevé du 09/12/2026) : « Les pertes peuvent former un champ de débris aux coordonnées du combat »,
à recycler par Opérations › Flotte › Recyclage. Le bot lit donc les Capteurs : une attaque dont le départ est une planète du joueur est un
combat « solo » (débris à l'adresse de la cible) ; une attaque dont l'arrivée est une planète du joueur est un combat « défense » (débris à
l'adresse de la planète attaquée). L'heure du combat est l'heure d'arrivée affichée ; le départ des recycleurs = combat + X secondes.

NON VÉRIFIÉ sur le vrai jeu : le texte exact d'une carte d'attaque dans les Capteurs, la présence du champ de débris à l'adresse de la cible juste
après le combat (et à partir de quand), et l'allure d'une flotte qui rentre (traitée ici comme du bruit : voir `combats_from_fleets`).
Ce module ne touche pas au jeu ; la partie « jeu » est dans `combat_recycle_pass.py`.
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from pathlib import Path

from .foundry import UNITS, clean_counts

FILE_NAME = "combat_recycle.json"
MAX_DELAY_SECONDS = 3600
MAX_SCAN_MINUTES = 60
MAX_JOBS = 50
SAME_COMBAT_SECONDS = 300  # même trajet relu : l'heure d'arrivée affichée bouge de quelques secondes (ou minutes) d'un relevé à l'autre
DISAPPEAR_MARGIN_SECONDS = 60  # une attaque qui disparaît des Capteurs à moins d'une minute de son heure s'est simplement résolue
FORGET_AFTER_SECONDS = 24 * 3600  # un combat est oublié (liste du suivi) 24 h après son heure
DEFAULT_SETTINGS: dict = {"delay_s": 30, "solo": True, "defense": True, "scan_minutes": 3}
EMPTY_STATE: dict = {"jobs": [], "last_scan_at": None, "scan_note": ""}

ATTACK = re.compile(r"attaque", re.I)
NOT_A_COMBAT = re.compile(r"group|retour|rentr", re.I)  # les attaques groupées sont lues dans Opérations ; une flotte qui rentre ne mène à aucun combat


class CombatRecycleError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def validate(data) -> dict:
    """Réglages complets et valides : délai après le combat (secondes), les deux cas surveillés, minutes entre deux lectures des Capteurs."""
    if not isinstance(data, dict):
        raise CombatRecycleError(["Réglages du recyclage de combat illisibles."])
    merged = {**DEFAULT_SETTINGS, **data}
    errors: list[str] = []
    delay, scan = merged["delay_s"], merged["scan_minutes"]
    if not isinstance(delay, int) or isinstance(delay, bool) or not 0 <= delay <= MAX_DELAY_SECONDS:
        errors.append(f"Délai après le combat : un entier de 0 à {MAX_DELAY_SECONDS} secondes.")
    if not isinstance(scan, int) or isinstance(scan, bool) or not 1 <= scan <= MAX_SCAN_MINUTES:
        errors.append(f"Lecture des Capteurs : un entier de 1 à {MAX_SCAN_MINUTES} minutes.")
    for name, label in (("solo", "Mes attaques"), ("defense", "Les attaques contre moi")):
        if not isinstance(merged[name], bool):
            errors.append(f"{label} : oui ou non.")
    if errors:
        raise CombatRecycleError(errors)
    return {"delay_s": delay, "solo": merged["solo"], "defense": merged["defense"], "scan_minutes": scan}


def combats_from_fleets(fleets: list[dict], own: dict[str, str], recent_targets: set[str] | None = None) -> list[dict]:
    """Combats à venir lus dans le relevé des Capteurs. `own` : {adresse: nom} des planètes du joueur.

    solo : départ d'une planète du joueur, arrivée ailleurs ; débris à l'adresse d'arrivée, recycleurs de la planète de départ.
    defense : arrivée sur une planète du joueur, départ ailleurs ; débris et recycleurs sur la planète attaquée.
    Une flotte qui rentre d'une de nos attaques (départ = une cible récente) n'est pas une attaque subie : `recent_targets` l'écarte."""
    found: list[dict] = []
    for fleet in fleets:
        kind, arrival = fleet.get("kind") or "", fleet.get("arrival_at")
        text = f"{kind} {fleet.get('text') or ''}"
        if arrival is None or not ATTACK.search(kind) or NOT_A_COMBAT.search(text):
            continue
        start, end = (fleet.get("origin") or {}).get("coords", ""), (fleet.get("destination") or {}).get("coords", "")
        if not start or not end:
            continue
        if start in own and end not in own:
            found.append(_combat("solo", fleet, end, own[start], arrival))
        elif end in own and start not in own and start not in (recent_targets or set()):
            found.append(_combat("defense", fleet, end, own[end], arrival))
    return found


def _combat(mode: str, fleet: dict, target: str, source: str, arrival: float) -> dict:
    return {"mode": mode, "key": fleet.get("key", ""), "target": target, "source": source, "combat_at": arrival,
            "from": (fleet.get("origin") or {}).get("name", ""), "to": (fleet.get("destination") or {}).get("name", "")}


def merge_jobs(jobs: list[dict], combats: list[dict], settings: dict, now: float) -> tuple[list[dict], list[str]]:
    """Fusionne les combats lus avec le suivi : un combat déjà suivi garde son état (et son heure est mise à jour), un nouveau est ajouté
    (seulement si son cas est surveillé et si le départ voulu n'est pas déjà passé de plus d'une minute), un combat en attente qui n'est
    plus affiché AVANT son heure (attaque rappelée) est retiré. Renvoie (suivi, phrases pour le journal)."""
    notes: list[str] = []
    out = [dict(job) for job in jobs]
    for combat in combats:
        job = _match(out, combat)
        if job is not None:
            if not job["state"]:
                job["combat_at"], job["depart_at"] = combat["combat_at"], combat["combat_at"] + settings["delay_s"]
            continue
        if not settings[combat["mode"]] or combat["combat_at"] + settings["delay_s"] < now - 60:
            continue
        out.append({**combat, "id": f"{combat['key']}@{round(combat['combat_at'])}", "depart_at": combat["combat_at"] + settings["delay_s"],
                    "state": "", "note": "", "counts": {}, "sent_at": None, "seen_at": now})
        notes.append(_new_sentence(combat, settings["delay_s"]))
    seen = {j["id"] for j in out if any(_same(j, c) for c in combats)}
    kept = []
    for job in out:
        if job["mode"] != "group" and not job["state"] and job["id"] not in seen and job["combat_at"] > now + DISAPPEAR_MARGIN_SECONDS:
            notes.append(f"combat prévu sur {job['target']} : l'attaque n'est plus affichée (rappelée ?), recyclage retiré")
            continue
        kept.append(job)
    return [j for j in kept if j["combat_at"] > now - FORGET_AFTER_SECONDS][-MAX_JOBS:], notes


def _same(job: dict, combat: dict) -> bool:
    return job["key"] == combat["key"] and abs(job["combat_at"] - combat["combat_at"]) <= SAME_COMBAT_SECONDS


def _match(jobs: list[dict], combat: dict) -> dict | None:
    same = [j for j in jobs if _same(j, combat)]
    return min(same, key=lambda j: abs(j["combat_at"] - combat["combat_at"])) if same else None


def _new_sentence(combat: dict, delay: int) -> str:
    what = "attaque de votre part" if combat["mode"] == "solo" else "attaque contre vous"
    return f"{what} repérée vers {combat['target']} ; recyclage de « {combat['source']} » programmé {delay} s après le combat"


def clamp_all(stock: dict[str, int]) -> dict[str, int]:
    """Tous les recycleurs en stock (ceux qui n'existent pas ou à zéro sont écartés)."""
    return clean_counts({unit: stock.get(unit, 0) for unit in UNITS})


class CombatRecycleStore:
    """Réglages, suivi des combats et dernière lecture des Capteurs (`combat_recycle.json`)."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._settings = copy.deepcopy(DEFAULT_SETTINGS)
        self._state = copy.deepcopy(EMPTY_STATE)
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf8"))  # type: ignore[union-attr]
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        try:
            self._settings = validate(saved.get("settings") or {})
        except CombatRecycleError:
            pass
        if isinstance(saved.get("state"), dict):
            self._state = {**copy.deepcopy(EMPTY_STATE), **saved["state"]}

    def _save(self) -> None:
        if self._path is None:
            return
        payload = json.dumps({"settings": self._settings, "state": self._state}, ensure_ascii=False, indent=1)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf8") as handle:
                handle.write(payload)
            os.replace(tmp, self._path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    @property
    def persistent(self) -> bool:
        return self._path is not None

    def get(self) -> dict:
        return copy.deepcopy(self._settings)

    def replace(self, data) -> dict:
        self._settings = validate(data)
        self._save()
        return self.get()

    def state(self) -> dict:
        return copy.deepcopy(self._state)

    def set_state(self, **values) -> dict:
        self._state = {**self._state, **copy.deepcopy(values)}
        self._save()
        return self.state()

    def update_job(self, job_id: str, **values) -> None:
        jobs = self.state()["jobs"]
        for job in jobs:
            if job["id"] == job_id:
                job.update(values)
        self.set_state(jobs=jobs)

    def pending(self) -> list[dict]:
        return sorted((j for j in self._state["jobs"] if not j["state"]), key=lambda j: j["depart_at"])

    def cancel_pending(self) -> int:
        """Annule les combats en attente (marqués « sauté » : ils restent dans le suivi, donc la lecture suivante ne les recrée pas)."""
        jobs, count = self.state()["jobs"], 0
        for job in jobs:
            if not job["state"]:
                job.update(state="skipped", note="annulé par vous")
                count += 1
        self.set_state(jobs=jobs)
        return count


def recent_targets(jobs: list[dict], now: float) -> set[str]:
    """Adresses de nos attaques récentes : une flotte qui en revient ne doit pas passer pour une attaque subie."""
    return {j["target"] for j in jobs if j["mode"] == "solo" and j["combat_at"] > now - 6 * 3600}


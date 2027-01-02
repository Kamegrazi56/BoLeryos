"""Fouilles : réglages (planètes de départ, Fouilles simultanées, durée et équipe de chaque Fouille, Mira Venn, délai avant
relance), relevé du jour et suivi.

Relevé sur le vrai jeu (2026-11-07) :
  - Opérations › Piliers › Fouille (`operations?method=PILLARS&mission=EXCAVATION`) : champ « Cible » (emplacement libre),
    héros (« Lancer sans héros » ou « Mira Venn »), une quantité par unité (1 à 5 000 unités au total), durée 3 h / 6 h / 12 h /
    24 h, compteurs « Fouilles actives » et « Missions actives », bouton « Lancer la fouille » ; une Fouille ne se rappelle pas ;
  - une seule Fouille active par joueur et par site ; les sites sont les emplacements libres de la Galaxie ;
  - les Fouilles en cours sont listées dans « Missions en cours » (origine, site, heure de fin, compte à rebours).

Réglages :
  - l'envoi commun : durée et équipe (une quantité par unité, 1 à 5 000 unités) ;
  - « toutes les planètes » (`planets` vide) avec `copies` Fouilles simultanées chacune, ou les planètes choisies, chacune avec
    son nombre de Fouilles simultanées ;
  - `per_slot` : chaque Fouille (1, 2, …) a sa propre durée et sa propre équipe (`fouilles` de la planète, ou `fouilles` commun
    avec « toutes les planètes »). Décoché, l'envoi commun vaut pour toutes, mais les réglages par Fouille restent en mémoire ;
  - `mira` : la planète dont la Fouille 1 part avec Mira Venn (« » : aucune) ;
  - le délai avant relance (minutes, tiré au hasard entre le minimum et le maximum) ;
  - `recheck_min` : vérification de secours (minutes, 30 par défaut) : délai maximal entre deux passages même quand aucune
    place n'est attendue ; 0 la désactive (le bot ne repasse alors qu'à l'heure d'une place libérée) ;
  - `recheck_kept_min` : dernier délai choisi (1 à 1440), gardé même quand la vérification est désactivée, pour le retrouver
    en la recochant, y compris après un rechargement de la page ;
  - `max_rt` : coût maximum en RT d'UNE Fouille (ligne « RT requis » de la page, relevée le 2026-11-22), `None` : aucun plafond ;
  - `sync` : « Relancer ensemble » (coché par défaut, GRAZI-254) : les Fouilles de même durée réglée repartent d'un seul passage,
    quand la dernière du groupe est relançable, et la Fouille avec Mira part plus tard pour arriver avec les autres (voir
    `excavation_sync`) ;
  - `long_sleep` : « Longue fouille pendant sommeil » : la dernière Fouille avant une pause du planning prend la durée qui finit au
    plus près du réveil (voir `long_excavation`) ; sans effet sans planning ou avec « Fonctionner hors planning » ;
  - `event_auto` : « Évènement Fouilles : durée choisie par le bot » (cochée par défaut, GRAZI-289) : pendant un évènement de
    Fouilles, le bot choisit la durée de chaque Fouille pour finir les objectifs (voir `excavation_event`) ; la relance groupée
    et la longue fouille pendant sommeil sont alors suspendues ;
  - `event_pre` : « Fouilles de 24 h la veille de l'ouverture » (cochée par défaut) ; `event_margin_min` : marge (minutes) entre
    la fin d'une Fouille et la fin de l'évènement (60 par défaut, une Fouille peut être retardée) ;
  - `event_arrival` : heure d'arrivée de la première vague (Fouilles de 24 h de la veille) le jour de l'ouverture ;
  - `event_schedule` : planning propre aux Fouilles pendant l'évènement, veille comprise (même format que le planning général ;
    `enabled` faux : le planning général s'applique). Il remplace le planning général pour les Fouilles seulement.
Le nombre de Fouilles réglées peut dépasser ce que le jeu permet à la fois (« Fouilles actives » : N / 6) ou ce que les sites
libres d'une planète offrent : le bot traite les planètes dans l'ordre, lance ce qui est possible et laisse le reste attendre.
L'ancien format (`lines` : planète, équipe, durée, places, Mira) est encore lu et converti.

Fichier `<data_dir>/excavations.json` : {"settings": {...}, "daily": {...}, "tracked": [...], "mira_cut": 0.03 | null, "event": {...} | null}.
`event` : évènement de Fouilles suivi, retenu par le bouton « Rechercher l'évènement » (identifiant, nom, ouverture, fin, objectifs
lus, résultat de la dernière recherche) ; les passages ne suivent que lui.
`mira_cut` : réduction de durée de Mira Venn mesurée par le bot sur une de ses Fouilles (fraction, 0,03 = −3 %).
`tracked` : les Fouilles suivies par le bot (planète, numéro de la Fouille `slot`, durée, site, fin, moment où la place est de
nouveau libre = fin + délai tiré au hasard entre le minimum et le maximum choisis par le joueur).
"""

from __future__ import annotations

import copy
import json
import math
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import planning
from .excavation_event import HHMM, after_event_night, arrival_at
from .exploration_map import ADDRESS_RE
from .planning import local_date

FILE_NAME = "excavations.json"
# Le jeu accepte aussi Rempart de Fer, Spectre du Rift, Surchargeur Plasmique et Faucheur Cinétique : retirés à la demande du
# joueur, qui ne les envoie jamais en Fouille.
UNITS = ("Soldat", "Scientifique", "Mineur")
DURATIONS = (3, 6, 12, 24)  # heures
MAX_TEAM = 5000
MAX_SLOTS = 10  # Fouilles simultanées par planète
MAX_PLANETS = 50
MAX_DELAY_MINUTES = 24 * 60
DEFAULT_RECHECK_MINUTES = 30  # vérification de secours : délai maximal entre deux passages (0 = désactivée)
MAX_RT = 1_000_000_000  # plafond de coût en RT par Fouille accepté dans les réglages
DEFAULT_EVENT_MARGIN_MINUTES = 60
MAX_EVENT_MARGIN_MINUTES = 12 * 60
SITES_KEPT = 10  # sites libres les plus proches gardés par planète au relevé du jour
DEFAULT_SETTINGS: dict = {
    "duration": DURATIONS[0], "units": {},  # envoi commun
    "copies": 1,  # Fouilles simultanées par planète avec « toutes les planètes »
    "fouilles": [],  # avec « toutes les planètes » et `per_slot` : [{"duration", "units"}] (Fouille 1, 2, …)
    "planets": [],  # [] = toutes les planètes ; sinon [{"name", "copies", "fouilles": [{"duration", "units"}]}]
    "per_slot": False,
    "mira": "",
    "delay_min": None, "delay_max": None,
    "max_rt": None,  # coût maximum en RT d'une Fouille ; None = pas de plafond
    "long_sleep": False,  # « Longue fouille pendant sommeil » : dernière Fouille avant la pause du planning allongée
    "sync": True,  # « Relancer ensemble » : les Fouilles de même durée partent et arrivent ensemble (GRAZI-254)
    "event_auto": True,  # pendant un évènement de Fouilles, le bot choisit la durée de chaque Fouille (GRAZI-289)
    "event_pre": True,  # dans les 24 h avant l'ouverture, Fouilles de 24 h qui finissent après l'ouverture
    "event_margin_min": DEFAULT_EVENT_MARGIN_MINUTES,  # une Fouille doit finir au moins cette marge avant la fin de l'évènement
    # Planning propre aux Fouilles pendant l'évènement (veille comprise), à la place du planning général (demande du 18/12/2026)
    "event_schedule": copy.deepcopy(planning.DEFAULT_SETTINGS),
    "event_arrival": "",  # « HH:MM » : arrivée de la première vague le jour de l'ouverture ("" : 15 min après l'ouverture)
    "recheck_min": DEFAULT_RECHECK_MINUTES,  # vérification de secours, en minutes ; 0 = désactivée
    "recheck_kept_min": DEFAULT_RECHECK_MINUTES,  # dernier délai choisi, retrouvé en recochant la case
}
# `tried` : planètes dont les sites ont été relevés ce jour-là ; une planète choisie après le relevé l'est au passage suivant.
EMPTY_DAILY: dict = {"day": "", "scanned_at": None, "source": "", "error": "", "max_active": None, "sites": {}, "tried": []}


class ExcavationError(Exception):
    def __init__(self, errors: list[str]) -> None:
        super().__init__(" ; ".join(errors))
        self.errors = errors


def today() -> str:
    return local_date()  # date française, pas celle du conteneur


def _int_in(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _rt_limit_ok(value) -> bool:
    """Plafond de RT : nombre (entier ou décimal) strictement positif ; le coût réel est fractionnaire (« 0,077 RT »)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 < value <= MAX_RT


def _send(raw, where: str, errors: list[str]) -> dict:
    """Durée + équipe d'une Fouille (commune ou propre), nettoyées ; l'équipe complète est vérifiée à part (`_team_problem`)."""
    if not isinstance(raw, dict):
        errors.append(f"{where} : illisible.")
        return {"duration": DURATIONS[0], "units": {}}
    duration = raw.get("duration", DURATIONS[0])
    if duration not in DURATIONS or isinstance(duration, bool):
        errors.append(f"{where} : durée de 3, 6, 12 ou 24 heures.")
        duration = DURATIONS[0]
    units: dict[str, int] = {}
    raw_units = raw.get("units", {})
    if not isinstance(raw_units, dict):
        errors.append(f"{where} : une quantité par unité.")
    else:
        for name, qty in raw_units.items():
            if name not in UNITS:
                errors.append(f"{where} : unité non autorisée en Fouille ({name}).")
            elif not _int_in(qty, 0, MAX_TEAM):
                errors.append(f"{where} : la quantité de « {name} » doit être un nombre entier de 0 à {MAX_TEAM}.")
            elif qty > 0:
                units[name] = qty
    return {"duration": duration, "units": units}


def _team_problem(units: dict) -> str:
    total = sum(units.values())
    return "" if 1 <= total <= MAX_TEAM else f"l'équipe doit compter de 1 à {MAX_TEAM} unités (actuellement {total})"


def _sends(raw, where: str, errors: list[str]) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_SLOTS:
        errors.append(f"{where} : {MAX_SLOTS} Fouilles au plus.")
        return []
    return [_send(f, f"{where}, Fouille {k}", errors) for k, f in enumerate(raw, 1)]


def _from_lines(data: dict) -> dict:
    """Ancien format (`lines`) → nouveau : les lignes d'une planète deviennent ses Fouilles (Mira avec la Fouille 1)."""
    lines = [ln for ln in data.get("lines") or [] if isinstance(ln, dict)]
    planets: dict[str, dict] = {}
    mira = ""
    for ln in sorted(lines, key=lambda x: not x.get("mira")):  # la ligne de Mira en tête de sa planète
        name = ln.get("planet") if isinstance(ln.get("planet"), str) else ""
        slots = ln.get("slots", 1) if _int_in(ln.get("slots", 1), 1, MAX_SLOTS) else 1
        entry = planets.setdefault(name, {"name": name, "copies": 0, "fouilles": []})
        entry["fouilles"] += [{"duration": ln.get("duration"), "units": ln.get("units", {})}] * slots
        entry["copies"] = min(len(entry["fouilles"]), MAX_SLOTS)
        if ln.get("mira") is True and not mira:
            mira = name
    first = lines[0] if lines else {}
    return {"duration": first.get("duration", DURATIONS[0]), "units": first.get("units", {}), "copies": 1, "fouilles": [],
            "planets": [{**p, "fouilles": p["fouilles"][:MAX_SLOTS]} for p in planets.values()], "per_slot": bool(lines),
            "mira": mira, "delay_min": data.get("delay_min"), "delay_max": data.get("delay_max"), "max_rt": None}


def validate(data, known_planets: list[str] | None = None) -> dict:
    """Réglages complets et valides, ou ExcavationError (messages en français). Le total des Fouilles réglées n'est pas borné
    par le maximum du jeu : ce qui ne peut pas partir attend une place libre."""
    if not isinstance(data, dict):
        raise ExcavationError(["Réglages de fouille illisibles."])
    if "lines" in data and "planets" not in data:
        data = _from_lines(data)
    errors: list[str] = []
    common = _send({"duration": data.get("duration", DURATIONS[0]), "units": data.get("units", {})}, "Envoi", errors)
    copies = data.get("copies", 1)
    if not _int_in(copies, 1, MAX_SLOTS):
        errors.append(f"Fouilles simultanées : de 1 à {MAX_SLOTS}.")
        copies = 1
    per_slot = data.get("per_slot", False)
    if not isinstance(per_slot, bool):
        errors.append("Réglages différents par Fouille : oui ou non.")
        per_slot = False
    fouilles = _sends(data.get("fouilles", []), "Toutes les planètes", errors)
    planets: list[dict] = []
    raw_planets = data.get("planets", [])
    if not isinstance(raw_planets, list) or len(raw_planets) > MAX_PLANETS:
        errors.append("Planètes : toutes, ou une liste de planètes.")
        raw_planets = []
    for raw in raw_planets:
        name = raw.get("name") if isinstance(raw, dict) else None
        if not isinstance(name, str) or not name.strip():
            errors.append("Planètes : choisissez la planète de départ.")
            continue
        name = name.strip()
        if any(p["name"] == name for p in planets):
            continue
        if known_planets and name not in known_planets:
            errors.append(f"Planète inconnue ({name}), relancez le scan des planètes.")
            continue
        count = raw.get("copies", 1)
        if not _int_in(count, 1, MAX_SLOTS):
            errors.append(f"{name} : Fouilles simultanées de 1 à {MAX_SLOTS}.")
            continue
        planets.append({"name": name, "copies": count, "fouilles": _sends(raw.get("fouilles", []), name, errors)})
    mira = data.get("mira", "")
    if not isinstance(mira, str):
        errors.append("Mira Venn : une planète de départ, ou aucune.")
        mira = ""
    mira = mira.strip()
    if mira and planets and mira not in {p["name"] for p in planets}:
        errors.append(f"Mira Venn : {mira} n'est pas une planète de départ.")
    elif mira and not planets and known_planets and mira not in known_planets:
        errors.append(f"Mira Venn : planète inconnue ({mira}).")
    delay_min, delay_max = data.get("delay_min"), data.get("delay_max")
    if not _int_in(delay_min, 0, MAX_DELAY_MINUTES) or not _int_in(delay_max, 0, MAX_DELAY_MINUTES):
        errors.append(f"Délai avant relance : choisissez un minimum et un maximum (0 à {MAX_DELAY_MINUTES} minutes).")
    elif delay_min > delay_max:
        errors.append("Délai avant relance : le minimum dépasse le maximum.")
    max_rt = data.get("max_rt")
    if max_rt is not None and not _rt_limit_ok(max_rt):
        errors.append(f"Coût maximum en RT : un nombre supérieur à 0 (décimales acceptées, jusqu'à {MAX_RT}), ou vide pour aucun plafond.")
        max_rt = None
    long_sleep = data.get("long_sleep", False)
    if not isinstance(long_sleep, bool):
        errors.append("Longue fouille pendant sommeil : oui ou non.")
        long_sleep = False
    sync = data.get("sync", True)  # absent (anciens réglages) : coché, comme demandé par le joueur
    if not isinstance(sync, bool):
        errors.append("Relancer ensemble : oui ou non.")
        sync = True
    event_auto = data.get("event_auto", True)  # absent (anciens réglages) : cochée, choix du joueur
    if not isinstance(event_auto, bool):
        errors.append("Évènement Fouilles : oui ou non.")
        event_auto = True
    event_pre = data.get("event_pre", True)
    if not isinstance(event_pre, bool):
        errors.append("Fouilles de 24 h la veille de l'ouverture : oui ou non.")
        event_pre = True
    margin = data.get("event_margin_min", DEFAULT_EVENT_MARGIN_MINUTES)
    if not _int_in(margin, 0, MAX_EVENT_MARGIN_MINUTES):
        errors.append(f"Marge avant la fin de l'évènement : de 0 à {MAX_EVENT_MARGIN_MINUTES} minutes.")
        margin = DEFAULT_EVENT_MARGIN_MINUTES
    try:
        schedule = planning.validate(data.get("event_schedule") or planning.DEFAULT_SETTINGS)
    except planning.PlanningError as exc:
        errors.extend(f"Planning de l'évènement : {e}" for e in exc.errors)
        schedule = copy.deepcopy(planning.DEFAULT_SETTINGS)
    arrival = data.get("event_arrival", "") or ""
    if not isinstance(arrival, str) or (arrival and not HHMM.match(arrival)):
        errors.append("Heure d'arrivée de la première vague : au format HH:MM.")
        arrival = ""
    recheck = data.get("recheck_min", DEFAULT_RECHECK_MINUTES)  # absent (anciens réglages) : 30 minutes comme avant
    if not _int_in(recheck, 0, MAX_DELAY_MINUTES):
        errors.append(f"Vérification de secours : de 1 à {MAX_DELAY_MINUTES} minutes, ou 0 pour la désactiver.")
        recheck = DEFAULT_RECHECK_MINUTES
    kept = recheck if recheck > 0 else data.get("recheck_kept_min")  # désactivée : on garde le dernier délai choisi
    if recheck == 0 and not _int_in(kept, 1, MAX_DELAY_MINUTES):
        kept = DEFAULT_RECHECK_MINUTES  # absent ou illisible : 30 minutes, sans refuser l'enregistrement
    out = {**common, "copies": copies, "fouilles": fouilles, "planets": planets, "per_slot": per_slot, "mira": mira,
           "delay_min": delay_min, "delay_max": delay_max, "max_rt": max_rt, "long_sleep": long_sleep, "sync": sync,
           "event_auto": event_auto, "event_pre": event_pre, "event_margin_min": margin,
           "event_schedule": schedule, "event_arrival": arrival, "recheck_min": recheck, "recheck_kept_min": kept}
    if not errors:  # chaque Fouille qui partira doit avoir une équipe complète
        for slot in slots(out, [] if planets else ["toutes les planètes"]):
            problem = _team_problem(slot["units"])
            if problem:
                where = "Envoi" if slot["common"] else f"{slot['planet']}, Fouille {slot['index'] + 1}"
                if f"{where} : {problem}." not in errors:
                    errors.append(f"{where} : {problem}.")
    if errors:
        raise ExcavationError(errors)
    return out


def slots(settings: dict, all_planets: list[str]) -> list[dict]:
    """Fouilles réglées, planète par planète : {"planet", "index", "duration", "units", "mira", "common"}.
    `common` : la Fouille prend l'envoi commun (option décochée, ou Fouille sans réglage propre)."""
    common = {"duration": settings["duration"], "units": settings["units"]}
    entries = settings["planets"] or [{"name": p, "copies": settings["copies"], "fouilles": settings["fouilles"]} for p in all_planets]
    out = []
    for entry in entries:
        for k in range(entry["copies"]):
            own = entry["fouilles"][k] if settings["per_slot"] and k < len(entry["fouilles"]) else None
            out.append({"planet": entry["name"], "index": k, **(own or common), "common": own is None,
                        "mira": k == 0 and entry["name"] == settings["mira"]})
    return out


def describe(slot: dict) -> str:
    team = ", ".join(f"{q} {n}" for n, q in slot["units"].items())
    return f"{slot['planet']}, Fouille {slot['index'] + 1}, {slot['duration']} h, {team}" + (", avec Mira Venn" if slot["mira"] else "")


class ExcavationStore:
    """Réglages, relevé du jour et Fouilles suivies, gardés dans `excavations.json` (en mémoire seulement sans dossier de données)."""

    def __init__(self, data_dir: str | None) -> None:
        folder = Path(data_dir) if data_dir and os.path.isdir(data_dir) else None
        self._path = folder / FILE_NAME if folder else None
        self._settings = copy.deepcopy(DEFAULT_SETTINGS)
        self._daily = copy.deepcopy(EMPTY_DAILY)
        self._tracked: list[dict] = []
        self.returning_slots: set[tuple[str, int]] = set()
        self.pending_slots: dict[tuple[str, int], float] = {}
        self._mira_cut: float | None = None
        self._event: dict | None = None
        self._strategy: dict | None = None  # stratégie de l'évènement calculée puis éventuellement modifiée par le joueur
        if self._path is not None:
            self._load()

    def _load(self) -> None:
        try:
            saved = json.loads(self._path.read_text(encoding="utf8"))  # type: ignore[union-attr]
        except (OSError, ValueError):
            return  # absent ou illisible : valeurs par défaut
        if not isinstance(saved, dict):
            return
        try:
            self._settings = validate(saved.get("settings") or {})
        except ExcavationError:
            pass  # réglages refusés : rien ne sera lancé
        daily = saved.get("daily")
        if isinstance(daily, dict) and isinstance(daily.get("sites"), dict):
            self._daily = {**copy.deepcopy(EMPTY_DAILY), **daily}
            if not isinstance(daily.get("tried"), list):  # relevé d'avant `tried`
                self._daily["tried"] = list(daily["sites"])
        tracked = saved.get("tracked")
        if isinstance(tracked, list):
            # `slot` absent (suivi d'avant les Fouilles numérotées) : attribué au prochain passage (voir sync_tracked).
            self._tracked = [t for t in tracked if isinstance(t, dict) and {"planet", "duration", "site", "end", "ready"} <= t.keys()]
        cut = saved.get("mira_cut")
        if isinstance(cut, (int, float)) and not isinstance(cut, bool) and 0 <= cut <= 0.6:
            self._mira_cut = float(cut)
        strategy = saved.get("strategy")
        if isinstance(strategy, dict) and isinstance(strategy.get("lanes"), list):
            self._strategy = strategy
        event = saved.get("event")
        if isinstance(event, dict) and (event.get("id") or event.get("searched_at")):
            self._event = event

    @property
    def persistent(self) -> bool:
        return self._path is not None

    def get(self) -> dict:
        return copy.deepcopy(self._settings)

    def replace(self, data, known_planets: list[str] | None = None) -> dict:
        self._settings = validate(data, known_planets)
        self._save()
        return self.get()

    def daily(self) -> dict:
        return copy.deepcopy(self._daily)

    def daily_due(self) -> bool:
        return self._daily["day"] != today()

    def candidate_sites(self, planet: str, current: list[dict], incomplete: bool) -> list[dict]:
        """Les adresses relues ont priorité. Un doublon ne doit pas consommer la place de Mira."""
        previous = self._daily["sites"].get(planet) if incomplete else None
        candidates: dict[str, dict] = {}
        for rows, remembered in ((current, False), (previous, True)):
            if not isinstance(rows, list):
                continue
            for site in rows:
                address = site.get("address") if isinstance(site, dict) else None
                if isinstance(address, str) and ADDRESS_RE.fullmatch(address) and address not in candidates:
                    candidates[address] = {**site, "source": "mémoire"} if remembered else site
        return list(candidates.values())[:SITES_KEPT]

    def set_daily(self, sites: dict, max_active, source: str, error: str = "", tried: list[str] | None = None) -> dict:
        self._daily = {"day": today(), "scanned_at": time.time(), "source": source, "error": error,
                       "max_active": max_active, "sites": copy.deepcopy(sites), "tried": list(tried if tried is not None else sites)}
        self._save()
        return self.daily()

    def add_sites(self, sites: dict, tried: list[str], error: str = "") -> dict:
        """Complète le relevé du jour avec des planètes de départ choisies après lui."""
        errors = " ; ".join(e for e in (self._daily["error"], error) if e)
        self._daily = {**self._daily, "sites": {**self._daily["sites"], **copy.deepcopy(sites)},
                       "tried": [*self._daily["tried"], *(p for p in tried if p not in self._daily["tried"])], "error": errors}
        self._save()
        return self.daily()

    def set_daily_error(self, error: str) -> None:
        self._daily = {**self._daily, "error": error}
        self._save()

    def tracked(self) -> list[dict]:
        return copy.deepcopy(self._tracked)

    def set_tracked(self, tracked: list[dict]) -> None:
        self._tracked = copy.deepcopy(tracked)
        self._save()

    def mira_cut(self) -> float | None:
        """Réduction de durée de Mira Venn mesurée (fraction), None tant qu'aucune Fouille avec Mira n'a été mesurée."""
        return self._mira_cut

    def set_mira_cut(self, cut: float) -> None:
        if cut != self._mira_cut:
            self._mira_cut = cut
            self._save()

    def event(self) -> dict | None:
        """Dernier état lu de l'évènement de Fouilles (voir excavation_event.summary), None : aucun."""
        return copy.deepcopy(self._event)

    def follows_returns(self, now: float) -> bool:
        """Après l'ouverture, les retours remplacent la grille si elle est décochée."""
        ev = self._event or {}
        return bool(self.event_running(now) and ev.get("starts_at") and ev["starts_at"] <= now
                    and not self._settings["event_schedule"]["enabled"])

    def event_return_at(self, now: float) -> float | None:
        """Une échéance passée reste due tant que le jeu n'a pas confirmé le retour."""
        if not self.follows_returns(now):
            return None
        returns = [t.get("return_at", t["end"]) for t in self._tracked if t.get("slot") is not None]
        return min([*returns, *self.pending_slots.values()], default=None)

    def defer_slot(self, slot: dict, due: float) -> None:
        """Une place revenue reste à servir même si la carte ou son départ prévu impose une attente."""
        key = (slot["planet"], slot["index"])
        now = time.time()
        if self.follows_returns(now) and key in self.returning_slots and due < (self._event.get("ends_at") or float("inf")):
            self.pending_slots[key] = due

    def retry_map(self, slot: dict) -> None:
        """Une lecture ratée bloque aussi les autres places revenues de cette planète."""
        now = time.time()
        if not self.event_running(now):
            return
        planet = slot["planet"]
        keys = {(planet, slot["index"])}
        if self.follows_returns(now):
            keys = {key for key in self.returning_slots if key[0] == planet}
        for key in keys:
            self.pending_slots.setdefault(key, now + 60)

    def night_wait(self, slot: dict | None = None) -> float:
        """Temps avant la reprise des Fouilles de l'évènement, zéro hors du repos nocturne."""
        now = time.time()
        if not self._settings.get("event_auto", True) or not self._event:
            return 0
        if self.follows_returns(now):
            if slot is None and (self.returning_slots or self.event_return_at(now) is not None):
                return 0
            if slot and (slot["planet"], slot["index"]) in self.returning_slots:
                return 0
        wait = after_event_night(now, self._event) - now
        if not wait:
            return 0
        schedule = self._settings["event_schedule"]
        if not schedule["enabled"]:
            return wait
        # Le minuteur global consulte déjà le planning. Au lancement on revérifie la plage,
        # qui peut avoir fermé pendant la lecture de la carte.
        if slot is None:
            return 0
        delay = planning.resume_in(schedule, datetime.fromtimestamp(now, planning.TIMEZONE))
        if delay != 0:
            return delay if delay is not None else wait
        strategy = self._strategy or {}
        if strategy.get("specific_hours") and strategy.get("event_id") == self._event.get("id"):
            key = (slot["planet"], slot["index"])
            if not any((lane["planet"], lane["index"]) == key for lane in strategy["lanes"]):
                return wait
        return 0

    def event_window_start(self) -> float | None:
        """Début de la période de l'évènement pour les Fouilles : départ de la Fouille de 24 h de la veille (ouverture − 23 h 45)
        si la veille est cochée, sinon l'ouverture. None : aucun évènement suivi (ou case décochée)."""
        ev = self._event
        if not ev or not ev.get("id") or not self._settings.get("event_auto", True) or not ev.get("starts_at"):
            return None
        if not self._settings.get("event_pre", True):
            return ev["starts_at"]
        return self.event_arrival() - 24 * 3600

    def event_arrival(self) -> float | None:
        """Heure d'arrivée de la première vague (réglage « HH:MM » le jour de l'ouverture). None : aucun évènement suivi."""
        ev = self._event
        if not ev or not ev.get("starts_at"):
            return None
        return arrival_at(ev["starts_at"], self._settings.get("event_arrival"))

    def event_running(self, now: float | None = None) -> bool:
        """Le bot gère un évènement de Fouilles (case cochée) : en cours, ou depuis le départ de la veille. Pendant ce temps,
        chaque Fouille repart seule (durées différentes) et les Fouilles travaillent jour et nuit (sauf planning de l'évènement)."""
        now = time.time() if now is None else now
        ev = self._event
        if not ev or not ev.get("id") or not self._settings.get("event_auto", True):
            return False
        start, ends = self.event_window_start(), ev.get("ends_at")
        return (start is None or now >= start) and (ends is None or ends > now)

    def set_event_settings(self, patch: dict) -> dict:
        """Réglages de l'onglet de l'évènement (`event_auto`, `event_pre`, `event_margin_min`), vérifiés avec les autres ;
        le reste des réglages est inchangé. Lève ExcavationError si une valeur est refusée."""
        errors = []
        for key in ("event_auto", "event_pre"):
            if key in patch and not isinstance(patch[key], bool):
                errors.append("Case de l'évènement : oui ou non.")
        if "event_margin_min" in patch and not _int_in(patch["event_margin_min"], 0, MAX_EVENT_MARGIN_MINUTES):
            errors.append(f"Marge avant la fin de l'évènement : de 0 à {MAX_EVENT_MARGIN_MINUTES} minutes.")
        if "event_arrival" in patch and not (patch["event_arrival"] == "" or (isinstance(patch["event_arrival"], str) and HHMM.match(patch["event_arrival"]))):
            errors.append("Heure d'arrivée de la première vague : au format HH:MM.")
        if "event_schedule" in patch:
            try:
                patch = {**patch, "event_schedule": planning.validate(patch["event_schedule"])}
            except planning.PlanningError as exc:
                errors.extend(f"Planning de l'évènement : {e}" for e in exc.errors)
        if errors:
            raise ExcavationError(errors)
        keys = ("event_auto", "event_pre", "event_margin_min", "event_schedule", "event_arrival")
        self._settings = {**self._settings, **{k: patch[k] for k in keys if k in patch}}
        self._save()
        return self.get()

    def event_schedule(self, now: float | None = None) -> dict | None:
        """Planning des Fouilles pendant l'évènement (veille comprise) : le planning de l'évènement s'il est coché, sinon aucun
        (elles travaillent jour et nuit : chaque Fouille repart dès sa fin, demande du 18/12/2026). None hors évènement : le
        planning général s'applique."""
        if not self.event_running(now):
            return None
        schedule = self._settings.get("event_schedule") or {}
        return copy.deepcopy(schedule if schedule.get("enabled") else planning.DEFAULT_SETTINGS)

    def strategy(self) -> dict | None:
        """Stratégie de l'évènement : {"event_id", "computed_at", "lanes": [{"planet", "index", "mira", "items":
        [{"start", "hours", "launched"}]}]}. None : pas encore calculée."""
        return copy.deepcopy(self._strategy)

    def set_strategy(self, strategy: dict | None, schedule: dict | None = None) -> None:
        old_strategy, old_settings = self._strategy, self._settings
        if schedule is not None:
            self._settings = {**self._settings, "event_schedule": planning.validate(schedule)}
        previous = self._strategy or {}
        self._strategy = copy.deepcopy(strategy)
        if self._strategy is not None:
            self._strategy["revision"] = previous.get("revision", 0) + 1
        try:
            self._save(strict=schedule is not None)
        except OSError as exc:
            self._strategy, self._settings = old_strategy, old_settings
            raise ExcavationError(["Écriture impossible. Votre brouillon reste ouvert."]) from exc

    def mark_launched(self, planet: str, index: int, start: float) -> None:
        """La Fouille prévue de cette place (départ `start`) est partie : la suivante sera celle d'après."""
        for lane in (self._strategy or {}).get("lanes", []):
            if lane["planet"] == planet and lane["index"] == index:
                for item in lane["items"]:
                    if item["start"] == start:
                        item["launched"] = True
        self._save()

    def set_event(self, event: dict | None) -> None:
        if (event or {}).get("id") != (self._event or {}).get("id"):
            self.pending_slots.clear()
        if event != self._event:
            self._event = copy.deepcopy(event)
            self._save()

    def _save(self, strict: bool = False) -> None:
        if not self._path:
            return
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".excavations-")
            with os.fdopen(fd, "w", encoding="utf8") as f:
                json.dump({"settings": self._settings, "daily": self._daily, "tracked": self._tracked, "mira_cut": self._mira_cut,
                       "event": self._event, "strategy": self._strategy}, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except OSError:
            if tmp:
                Path(tmp).unlink(missing_ok=True)
            if strict:
                raise

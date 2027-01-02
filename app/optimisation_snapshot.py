"""Relevés de l'instance courante. Aucun appel de jeu ni modification des listes."""

from __future__ import annotations

import time
from collections import Counter
from math import isclose
from typing import TYPE_CHECKING

from .economy_state import pending_until
from .explorations import plans
from .optimisation import Activity, advise
from .optimisation_rules import (
    BUILD_COST,
    LABELS,
    RESOURCES,
    UNIT_COST,
    Planet,
    levels,
    number,
    valid,
)
from .roi import PRODUCER_IDS
from .scan_cache import is_fresh

if TYPE_CHECKING:
    from .bot import BotSession


def _activity(bot: BotSession, tech: dict, now: float, inventory: dict) -> Activity:
    seen = bot.slots.seen()
    full = (is_fresh(seen.get("at"), 3600, now) and valid(seen.get("max")) and valid(seen.get("active"))
            and 0 < seen["max"] <= seen["active"])
    control = bot.optimisation
    # En consultation initiale, les anciennes listes restent visibles comme contexte.
    # Dès le choix d'un pilotage, seules les observations du jeu et les priorités comptent.
    research = {"planet": "", "queue": []} if control.policy.domains else bot.researches.get()
    goals = tuple(row["research"] for row in research["queue"] if row["level"] > tech.get(row["research"], 0))
    active = frozenset(fid for fid in control.policy.domains if control.active(fid))
    priority_lab = next((o.planet for o in control.priorities().values() if o.domain == "researches"), "")
    end = control.readings.science_end
    science_end = end if end and end > now else bot.researcher.next_due()
    science_end = max((pending_until(r, "tech", now) or 0 for r in inventory["planets"]), default=0) or science_end
    return Activity(
        minings=sum(1 for m in bot.minings.tracked() if m.get("phase") in ("aller", "extraction", "retour")
                    and (not m.get("end") or valid(m["end"]) and m["end"] > now)),
        mining_limit=tech.get("forage-orbital", 0) // 2, quota_full=bot.explorer.quota_blocked(),
        slots_full=full, lab=research["planet"], science_end=science_end, research_goals=goals,
        managed=active if control.policy.enabled else None, priority_lab=priority_lab,
        research_planet=control.policy.research_planet, planet_selection=control.policy.planet_selection,
    )


def _missions(bot: BotSession, p: Planet, plan: dict, now: float) -> None:
    if bot.optimisation.policy.domains:
        # La dernière expédition réellement partie donne un besoin, même si sa liste a changé.
        last = bot.explorer.units_memory.last_sent(p.name) or {}
        if not is_fresh(last.get("at"), 86400, now) or not isinstance(last.get("plan"), dict):
            return
        plan = {"composition": "manual", "units": last["plan"], "copies": last.get("copies", 1)}
    elif not plan or plan["method"] != "PILLARS" or not bot.scheduler.store.get("explorations")["enabled"]:
        return
    # Le radar est commun au compte. En cas de doute, attendre pour toutes les origines concernées.
    p.returning = any(t > now for t in bot.explorer._returns)
    if plan["composition"] == "manual":
        units = plan["units"]
    elif plan["composition"] == "auto":
        previous = bot.explorer.units_memory.last_sent(p.name) or {}
        if not is_fresh(previous.get("at"), 86_400, now):
            return
        if not isinstance(previous.get("plan"), dict):
            return
        units = {k: v for k, v in previous["plan"].items() if k in plan["auto_units"]}
    else:
        return
    for key in UNIT_COST:
        n = units.get(LABELS[key])
        if not valid(n) or not n:
            continue
        target = int(n * plan["copies"])
        p.request_units(key, target, f"Compléter les {number(target)} unités prévues pour la prochaine vague.")


def _troops(bot: BotSession, p: Planet, lines: list[dict], now: float) -> None:
    deadline = max((end for (name, _), end in bot.recruiter._cooldown.items() if name == p.name), default=0)
    remaining = deadline - time.monotonic()
    if remaining > 0:
        p.training, p.training_estimated = True, True
        p.training_end = round(now + remaining)
        batch = bot.recruiter.batches.get(p.name)
        if batch and batch[2] > now:
            p.training_jobs = [{"id": batch[0], "target": batch[1]}]
            p.training_end = batch[2]
    for line in bot.recruiter._lines_for(p.name, lines):
        key = line["population"]
        if bot.optimisation.manages("populations") and line["mode"] != "target":
            continue  # Les lots fixes et MAX restent dans la liste, jamais répétés par le pilote.
        if bot.populations.is_done(line, p.name) or line["mode"] not in ("target", "fixed"):
            continue
        if line["mode"] == "target":
            reason = f"Atteindre les {number(line['amount'])} unités demandées dans Population."
        else:
            reason = "Lot demandé dans Population, sous réserve des prochaines dépenses."
        p.request_units(key, line["amount"], reason, fixed=line["mode"] == "fixed")


def _projects(bot: BotSession, p: Planet, settings: dict, now: float) -> None:
    targets = settings["planets"] or [p.name]
    lines = bot.builder._lines_for(p.name, settings["queue"], targets)
    p.objectives = [ln["building"] for ln in lines if ln["level"] > p.buildings.get(ln["building"], 0)]
    booking = bot.transporter.bookings.get(p.name)
    if booking and booking[0] in BUILD_COST and booking[1] > p.buildings.get(booking[0], 0):
        p.reserved = booking[0]
    state = bot.builder._states.get(p.name, {})
    end = state.get("end")
    if end and end > now:
        p.building_end = end
        p.building_estimated = state.get("estimated", False)
        if state.get("item") in BUILD_COST:
            p.building_jobs = [{"id": state["item"], "target": state["target"]}]


def _stocks(p: Planet, scanned: dict, table: dict, scanned_at: float | None, read_at: float | None) -> None:
    """Un budget vient d'un seul relevé. Le menu du navigateur peut afficher des valeurs abrégées."""
    menu = scanned.get("stock_source") != "api"
    stock = {k: scanned[k] for k in RESOURCES if valid(scanned.get(k))}
    complete = isinstance(table, dict) and all(valid(table.get(k)) for k in RESOURCES)
    if complete and valid(read_at) and read_at >= (scanned_at or 0):
        p.stock = {k: table[k] for k in RESOURCES}
        p.stock_at = read_at
        # Comparer deux lectures rapprochées seulement. Une production ou une livraison peut intervenir ensuite.
        if (scanned_at and read_at - scanned_at <= 60
                and any(not isclose(n, table[k], rel_tol=.1, abs_tol=1) for k, n in stock.items())):
            p.stock_warning = "Les stocks du scan et de l’inventaire divergent. Calcul sur l’inventaire."
        return
    p.stock, p.stock_at = stock, scanned_at
    if menu:
        p.stock_warning = "Stocks du menu à vérifier dans l’inventaire. Relire le jeu avant de dépenser."


def _planet(row: dict, cards: dict, roi_newer: bool) -> Planet:
    units = {k: n for k, n in row.get("units", {}).items() if k in UNIT_COST and type(n) is int and valid(n)}
    buildings = levels(row.get("levels", {}))
    prices = {k: v for k, v in cards.items() if k in PRODUCER_IDS and isinstance(v, dict)
              and ("coords" not in v or v["coords"] == row.get("coords", ""))
              and v.get("level") == buildings.get(k) and isinstance(v.get("costs"), dict)}
    pending = roi_newer and any(c.get("pending") for c in prices.values())
    jobs = [{"id": k, "target": buildings[k] + 1} for k, card in prices.items()
            if pending and card.get("pending") and k in buildings]
    return Planet(row["name"], buildings, units, {}, prices, pending=pending, building_jobs=jobs)


def _apply_readings(bot: BotSession, p: Planet, coords: str, now: float) -> None:
    readings = bot.optimisation.readings
    observed = readings.planets.get(p.name)
    if not observed or observed.coords != coords:
        return
    # Les trois mines peuvent avoir été relues séparément depuis le relevé complet.
    if readings.for_planet(p.name, coords, now):
        p.cards.update({k: v for k, v in observed.cards.items() if k not in PRODUCER_IDS
                        and (k not in BUILD_COST or v.get("level") == p.buildings.get(k))})
    if observed.building_end and observed.building_end > now:
        p.building_end, p.building_estimated = observed.building_end, False
        if observed.building_job:
            p.building_jobs = [observed.building_job]
    if observed.training_end and observed.training_end > now:
        p.training_end, p.training_estimated = observed.training_end, False
        p.training, p.training_jobs = True, observed.training_jobs
    # Une file sans heure de fin connue ne doit pas geler les conseils toute la journée.
    if is_fresh(readings.at, 300, now):
        p.pending |= observed.busy and not observed.building_end
        if observed.training and not observed.training_end:
            p.training = True
            p.training_jobs = observed.training_jobs or p.training_jobs


def _jobs(row: dict, kind: str, now: float) -> list[dict]:
    jobs = row.get("jobs")
    entries = jobs.get(kind) if isinstance(jobs, dict) else None
    if not isinstance(entries, list):
        return []
    catalog = BUILD_COST if kind == "building" else UNIT_COST
    results = []
    for job in entries:
        if (not isinstance(job, dict) or not valid(job.get("until"), 10**11) or job["until"] <= now
                or not isinstance(job.get("id"), str) or job["id"] not in catalog):
            continue
        current = {"id": job["id"], "until": job["until"]}
        if type(job.get("target")) is int and 0 < job["target"] <= (500 if kind == "building" else 10**9):
            current["target"] = job["target"]
        results.append(current)
    return results


def _queues(p: Planet, row: dict, now: float) -> None:
    """Les heures fournies par le jeu restent valables pendant toute la durée du chantier."""
    if end := pending_until(row, "building", now):
        p.building_end, p.building_estimated = end, False
        current = _jobs(row, "building", now)
        levels = p.buildings.copy()
        for job in current:
            key = job["id"]
            if key in levels:
                levels[key] = job.setdefault("target", levels[key] + 1)
        p.building_jobs = current or p.building_jobs
    if end := pending_until(row, "unit", now):
        p.training, p.training_end, p.training_estimated = True, end, False
        current = _jobs(row, "unit", now)
        if current and p.training_jobs and p.training_jobs[0]["id"] == current[0]["id"]:
            if quantity := p.training_jobs[0].get("target"):
                current[0].setdefault("target", quantity)
        p.training_jobs = current or p.training_jobs


def _planets(bot: BotSession, scan: dict, inventory: dict, roi: dict, now: float) -> list[Planet]:
    # Un inventaire partiel ne doit pas faire disparaître une planète connue.
    seen = scan["planets"]
    sources = list(seen)
    names_seen = {p["name"] for p in seen}
    matches = any(r["name"] in names_seen for r in inventory["planets"])
    if not seen or (matches and (inventory["read_at"] or 0) > (scan["scanned_at"] or 0)):
        coords_seen = {p["coords"] for p in seen if p.get("coords")}
        sources.extend(r for r in inventory["planets"] if r["name"] not in names_seen and r.get("coords") not in coords_seen)
    names = Counter(r["name"] for r in sources)
    by_name = {r["name"]: r for r in inventory["planets"]}
    by_coords = {r["coords"]: r for r in inventory["planets"] if r.get("coords")}
    missions, settings, troops = {}, {"queue": [], "planets": []}, []
    if not bot.optimisation.policy.domains:
        missions = {x["planet"]: x for x in plans(bot.explorations.get(), list(names))}
        settings, troops = bot.constructions.get(), bot.populations.get()["queue"]
    priorities = bot.optimisation.priorities()
    use_roi = is_fresh(roi["read_at"], 86400, now) and not roi["error"]
    newer = use_roi and roi["read_at"] >= (inventory["read_at"] or 0)
    planets = []
    for item in sources:
        name = item["name"]
        row = by_coords.get(item.get("coords")) or by_name.get(name, {})
        clash = row.get("coords") and item.get("coords") and row["coords"] != item["coords"]
        matched = not clash and row.get("name") == name and names[name] == 1
        if not matched:
            row = {"name": name}
        cards = roi["planets"].get(name, {}) if use_roi else {}
        p = _planet(row, cards if isinstance(cards, dict) else {}, newer)
        if name in names_seen:
            _stocks(p, item, row.get("stocks", {}), scan["scanned_at"], inventory["read_at"])
        _projects(bot, p, settings, now)
        _missions(bot, p, missions.get(name, {}), now)
        _troops(bot, p, troops, now)
        if matched:
            _apply_readings(bot, p, row.get("coords", ""), now)
            _queues(p, row, now)
        p.priority = priorities.get(name)
        p.single_plant = bot.optimisation.manages("constructions") and not p.buildings.get("centrale-a-impulsion")
        if p.priority and p.priority.domain == "populations":
            p.troops, p.unknown_unit = {}, ""
            p.request_units(p.priority.item, p.priority.target, "Ordre ponctuel. Atteindre l’effectif demandé.")
        planets.append(p)
    return planets


def _check_funding(result: dict, planets: list[Planet], warnings: list[str]) -> None:
    account_warning = bool(warnings)
    groups: dict[str, list[str]] = {}
    for p, row in zip(planets, result["planets"]):
        if p.stock_warning:
            groups.setdefault(p.stock_warning, []).append(p.name)
        if not account_warning and not p.stock_warning:
            continue
        choices = [row["building"], row["army"]]
        if result["research"].get("planet") == p.name:
            choices.append(result["research"])
        for choice in choices:
            if choice["status"] == "Finançable":
                choice["status"] = "À confirmer"
    for reason, names in groups.items():
        warnings.append(f"{', '.join(names)} — {reason}")


def snapshot(bot: BotSession) -> dict:
    now = time.time()
    scan, inventory, roi = bot.supervisor.scan_summary(), bot.inventory.get(), bot.roi.get()
    planets = _planets(bot, scan, inventory, roi, now)
    tech = levels(inventory["researches"]) if any(p.buildings for p in planets) else {}
    activity = _activity(bot, tech, now, inventory)
    result = advise(planets, tech, activity)
    for row, p in zip(result["planets"], planets):
        row["levels"] = p.buildings
        row["units"] = p.units
    warnings = []
    if scan["error"] or inventory["error"]:
        warnings.append("Dernier relevé incomplet. Les valeurs précédentes sont conservées.")
    stocks_at = min((p.stock_at for p in planets if p.stock_at), default=None)
    if not is_fresh(stocks_at, 3600, now) or not is_fresh(inventory["read_at"], 3600, now):
        warnings.append("Stocks ou inventaire absents ou vieux de plus d’une heure. Relire le jeu avant de dépenser.")
    for p in planets:
        if not p.buildings or len(p.stock) < 3:
            p.stock_warning = p.stock_warning or "Stocks ou niveaux incomplets. Vérifier la planète et relire le jeu."
    if planets and not tech:
        warnings.append("Niveaux de recherche indisponibles. Les bonus inconnus sont exclus des estimations.")
    complete = not warnings
    _check_funding(result, planets, warnings)
    for row, p in zip(result["planets"], planets):
        row["trusted"] = complete and not p.stock_warning
        _delivery(bot, row, now)
    readings = bot.optimisation.readings
    if readings.error:
        warnings.append(readings.error)
    choices = [result["research"]] + [row[k] for row in result["planets"] for k in ("building", "army")]
    return {
        **result, "technologies": tech, "inventory_at": inventory["read_at"], "stocks_at": stocks_at,
        "prices_at": roi["read_at"], "cards_at": readings.at, "progress": readings.progress,
        "estimates": any(c.get("cost") and not c.get("measured") for c in choices),
        "reading": bool(readings.progress or scan["scanning"] or bot.inventory_reader.reading or bot.roi_reader.reading),
        "warnings": warnings, "minings": activity.minings, "quota_full": activity.quota_full,
    }


def _delivery(bot: BotSession, row: dict, now: float) -> None:
    choice = row["building"]
    name = row["name"]
    arrival = bot.transporter.arrival(name)
    report = bot.optimisation.deliveries.get(name)
    if arrival and "next" not in choice:
        status = "Transport en cours" if report and report["shipments"] else "Livraison à vérifier"
        choice.update(status=status, until=arrival, reason="Relire les stocks à l’arrivée avant de construire.")
    if not report or (report["id"], report["target"]) != (choice.get("id"), choice.get("target")):
        return
    if arrival or (choice["status"] == "À financer" and now - report["at"] < 300):
        row["delivery"] = report
        if not arrival and report["planned"]:
            choice["status"] = "Finançable par transport"

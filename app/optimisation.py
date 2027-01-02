"""Conseils de progression. Un seul budget par planète et une seule recherche pour le compte."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import floor

from .optimisation_points import duration, forecast, funding_hours, points
from .optimisation_rules import (
    BUILD_COST,
    COMPUTER,
    CRYSTAL,
    ENERGY,
    FACTORY,
    HOURS,
    IMPULSE,
    IRON,
    LAB,
    LABELS,
    MATRIX,
    NAMES,
    RESOURCES,
    SCIENCE_COST,
    SOLAR,
    STORAGE,
    Advice,
    Planet,
    energy,
    missing,
    number,
    output,
    price,
    shortages,
    subtract,
    value,
    wait,
)
from .roi import FER_EQUIVALENT, PRODUCER_IDS, PRODUCERS, TIER_LEVELS


@dataclass(frozen=True)
class Activity:
    minings: int = 0
    mining_limit: int = 0
    quota_full: bool = False
    slots_full: bool = False
    lab: str = ""
    science_end: float | None = None
    research_goals: tuple[str, ...] = ()
    managed: frozenset[str] | None = None
    priority_lab: str = ""
    research_planet: str = ""
    planet_selection: dict[str, list[str]] = field(default_factory=dict)

    def reserves(self, domain: str, planet: str) -> bool:
        """En mode conseils seuls, simuler les trois dépenses comme avant."""
        if self.managed is None:
            return True
        selected = self.planet_selection.get(domain)
        return domain in self.managed and (selected is None or planet in selected)


def _pressure(planets: list[Planet], tech: dict) -> dict[str, float]:
    """Valoriser la ressource qui retarde les chantiers. Une semaine de pénurie double son poids."""
    need = dict.fromkeys(RESOURCES, 0.)
    supply = dict.fromkeys(RESOURCES, 0.)
    for p in planets:
        rates = output(p.buildings, tech, p.units.get("mineur", 0))
        costs = dict.fromkeys(RESOURCES, 0)
        # Une seule occurrence par bâtiment, pour ne pas additionner deux fois un même niveau.
        agenda = [p.reserved] if p.reserved else list(dict.fromkeys(p.objectives))[:3]
        for key in agenda or [IRON, CRYSTAL]:
            if key not in p.buildings or missing(key, p.buildings | tech):
                continue
            for k, n in p.construction(key, "").cost.items():
                costs[k] += n
        for k in RESOURCES:
            need[k] += max(0, costs[k] - p.stock.get(k, 0))
            supply[k] += rates[k]
    return {k: 1 + min(1., need[k] / max(1., supply[k] * HOURS)) for k in RESOURCES}


def _mine_path(p: Planet, tech: dict, key: str, rates: dict, weights: dict) -> tuple[float, Advice]:
    """Compare aussi le chemin court jusqu'au prochain palier, en payant chaque niveau."""
    level, resource = p.buildings[key], PRODUCER_IDS[key].resource
    first = p.construction(key, "")
    total = first.cost.copy()
    miners = p.units.get("mineur", 0)
    hours = duration(p, first)
    best = None
    direct = work = 0.
    for goal in range(level + 1, level + 4):
        if goal > level + 1:
            for k, amount in price(key, goal - 1).items():
                total[k] += amount
        direct += points(key, goal)
        work += hours * 1.55 ** (goal - level - 1)
        if goal > level + 1 and goal not in TIER_LEVELS:
            continue
        future = output({**p.buildings, key: goal}, tech, miners)
        delta = sum(future[k] - rates[k] for k in RESOURCES)
        gain = future[resource] - rates[resource]
        end = funding_hours(p.stock, total, rates) + work
        score = weights[resource] * (direct * 1000 + delta * (HOURS - end)) / sum(total.values()) if end <= HOURS else -end
        if best is None or score > best[0]:
            prefix = f"Vers le palier {goal}" if goal in TIER_LEVELS else f"Au niveau {goal}"
            why = f"{prefix}, gain estimé de {number(gain)} de {NAMES[resource]} par heure."
            if weights[resource] >= 1.5:
                why += " Cette ressource manque pour les chantiers de cette planète."
            best = score, Advice(key, level + 1, why, first.cost, first.measured)
    return best


def _power_path(p: Planet, tech: dict, key: str, demand: float) -> tuple[float, int]:
    """Comparer le coût de couvrir tout le déficit, y compris le combustible supplémentaire."""
    total, start = 0., p.buildings[key]
    for target in range(start + 1, start + 11):
        total += value(p.quote(key, target - 1)[0])
        supply, _ = energy({**p.buildings, key: target}, tech)
        if supply >= demand:
            if key == IMPULSE:
                extra = 12 * (target * 1.1**(target - 1) - start * 1.1**(start - 1))
                total += extra * HOURS * FER_EQUIVALENT["ether"]
            return total, target
    return float("inf"), start + 1


def _power(p: Planet, tech: dict, mine: Advice) -> Advice | None:
    """L'énergie supplémentaire compte seulement si elle sert à alimenter les mines."""
    made, used = energy(p.buildings, tech)
    _, needed = energy({**p.buildings, mine.key: mine.target}, tech)
    if made >= needed or SOLAR not in p.buildings:
        return None
    gap = (used if used > made else needed) - made
    reason = "actuellement" if used > made else f"avec {LABELS[mine.key]} {mine.target}"
    options = [SOLAR]
    if (not p.single_plant and IMPULSE in p.buildings and not missing(IMPULSE, p.buildings | tech)
            and p.stock.get("ether", 0) > 24 * 12 * (p.buildings[IMPULSE] + 1) * 1.1**p.buildings[IMPULSE]):
        options.append(IMPULSE)

    _, target, key = min((*_power_path(p, tech, k, needed), k) for k in options)
    warning = " Prévoir l’éther de fonctionnement." if key == IMPULSE else ""
    path = f" Viser le niveau {target} de la centrale." if target > p.buildings[key] + 1 else ""
    return p.construction(key, f"Déficit estimé de {number(gap)} d’énergie {reason}.{path}{warning}")


def _infrastructure(p: Planet, tech: dict, mine: Advice) -> Advice | None:
    """Les équipements deviennent intéressants si la planète a du travail à leur confier."""
    levels = p.buildings
    if mine.target in TIER_LEVELS or min(levels.get(IRON, 0), levels.get(CRYSTAL, 0)) < 20:
        return None
    if tech.get(COMPUTER, 0) >= 10 and MATRIX in levels and levels[MATRIX] < 2:
        for k in (FACTORY, LAB):
            if k in levels and levels[k] < 10 and not missing(k, levels | tech):
                return p.construction(k, "Atteindre le niveau 10 pour ouvrir la Matrice de Coalescence.")
        if not missing(MATRIX, levels | tech):
            return p.construction(MATRIX, "Réduire de 40 % la durée des prochains bâtiments et recherches ici.")
    if FACTORY in levels and levels[FACTORY] < 10 and len(p.objectives) >= 3:
        return p.construction(FACTORY, "Accélérer les travaux prévus sur cette planète.")
    return None


def _storage(p: Planet, project: Advice, rates: dict) -> Advice:
    blocked = p.too_small(project.cost)
    if blocked:
        why = f"Le coût de {LABELS[project.key]} {project.target} dépasse la capacité de base en {NAMES[blocked]}."
        return p.construction(STORAGE[blocked][0], why)
    # Un paiement immédiat peut suffire à éviter la saturation.
    if len(p.stock) == 3 and not shortages(p.stock, project.cost):
        return project
    for k in RESOURCES:
        cap = p.capacity(k)
        if cap and k in p.stock and rates[k] and p.stock[k] + 6 * rates[k] >= cap:
            if project.cost.get(k, 0) >= p.stock[k]:
                continue
            why = f"Stock de {NAMES[k]} au plafond de base d’ici 6 h. Un transfert peut aussi libérer de la place."
            return p.construction(STORAGE[k][0], why)
    return project


def _objective(p: Planet, tech: dict, key: str, reason: str) -> Advice | None:
    """Descendre vers le premier prérequis constructible, sans inventer un niveau manquant."""
    if key not in p.buildings:
        return None
    needs = missing(key, p.buildings | tech)
    if any(k not in BUILD_COST for k in needs):
        return None
    for k, level in needs.items():
        return _objective(p, tech, k, f"Atteindre le niveau {level} pour débloquer {LABELS[key]}.")
    return p.construction(key, reason)


def building(p: Planet, tech: dict, develop_lab: bool, weights: dict | None = None) -> Advice | None:
    if p.priority:
        order = p.priority
        if (order.domain != "constructions" or p.buildings.get(order.item) != order.target - 1
                or missing(order.item, p.buildings | tech) or p.reserved and p.reserved != order.item):
            return None
        return p.construction(order.item, "Ordre ponctuel. Les ressources de cette planète sont réservées.")
    rates = output(p.buildings, tech, p.units.get("mineur", 0))
    if p.reserved:
        return _objective(p, tech, p.reserved, "Un ravitaillement est déjà réservé pour cet objectif.")
    if len(PRODUCER_IDS.keys() & p.buildings.keys()) != 3 or SOLAR not in p.buildings:
        return None
    weights = weights or _pressure([p], tech)
    ranking = [_mine_path(p, tech, key, rates, weights) for key in PRODUCER_IDS]
    _, mine = max(ranking, key=lambda pair: pair[0])
    power = _power(p, tech, mine)
    if power:
        return _storage(p, power, rates)
    if develop_lab:
        lab = _objective(p, tech, LAB, "Ouvrir les premières recherches civiles au niveau 3.")
        if lab:
            return _storage(p, lab, rates)
    for troop in p.troops:
        for k, n in missing(troop, tech | p.buildings).items():
            if k in BUILD_COST:
                unlock = _objective(p, tech, k, f"Atteindre le niveau {n} pour former des unités de type {LABELS[troop]}.")
                if unlock:
                    return _storage(p, unlock, rates)
    project = _infrastructure(p, tech, mine) or mine
    for key in p.objectives:
        if key in PRODUCER_IDS or key in STORAGE_KEYS or key in (SOLAR, IMPULSE):
            continue
        goal = _objective(p, tech, key, "Objectif prévu dans Constructions, finançable avec le stock local.")
        if (goal and len(p.stock) == 3 and not shortages(p.stock, goal.cost)
                and shortages(p.stock, project.cost) and mine.target not in TIER_LEVELS):
            project = goal
            break
    return _storage(p, project, rates)


STORAGE_KEYS = {key for key, _ in STORAGE.values()}


def _science_priorities(planets: list[Planet], tech: dict, activity: Activity) -> dict[str, tuple[float, str]]:
    """Comparer des gains pour tout le compte, puis les limites effectivement rencontrées."""
    scores = {}
    for prod in PRODUCERS:
        if prod.research not in tech:
            continue
        future = {**tech, prod.research: tech[prod.research] + 1}
        gain = sum(output(p.buildings, future, 0)[prod.resource] - output(p.buildings, tech, 0)[prod.resource]
                   for p in planets if prod.resource not in p.stock or p.stock[prod.resource] < (p.capacity(prod.resource) or float("inf")))
        if gain > 0:
            scores[prod.research] = (1., f"Gain estimé de {number(gain)} de {NAMES[prod.resource]} par heure sur le compte.")
    deficits = sum(made < used for made, used in (energy(p.buildings, tech) for p in planets))
    scores[ENERGY] = (9., f"Déficit d’énergie estimé sur {deficits} planète(s).") if deficits else (.05, "Renforcer les centrales du compte.")
    scores[COMPUTER] = (12., "Toutes les places de mission relevées sont occupées.") if activity.slots_full else (.08, "Gagner une place de mission.")
    if activity.quota_full:
        scores["technologie-exploration"] = (10., "Quota quotidien atteint. Un niveau ouvre un départ de plus par jour.")
    level = tech.get("forage-orbital", 0)
    if activity.minings and activity.minings >= level // 2 and level < 10:
        target = (level // 2 + 1) * 2
        reason = f"{activity.minings} forages suivis. Une place de plus au niveau {target}, avec un appareil et un gisement libres."
        if activity.mining_limit < target // 2:
            reason += " Relever aussi la limite dans Forages."
        mature = sum(p.buildings.get(IRON, 0) >= 30 for p in planets) >= min(3, len(planets))
        scores["forage-orbital"] = (11. if mature and level == 7 else 1. if level < 8 else .1, reason)
    return scores


def _science_options(planets: list[Planet], tech: dict, activity: Activity) -> dict:
    scores = _science_priorities(planets, tech, activity)
    if any(len(PRODUCER_IDS.keys() & p.buildings.keys()) == 3 for p in planets):
        scores["ingenierie-miniere"] = (2., "Réduire le coût des futures mines sur toutes les planètes.")
    if activity.minings or activity.quota_full:
        scores["technologie-hyperespace"] = (.4, "Réduire les temps de trajet des flottes.")
        scores["efficience-etherique"] = (.7, "Réduire la consommation de carburant des flottes.")
        scores["infrastructures"] = (.15, "Augmenter le fret disponible pour les transports.")
    for key in activity.research_goals:
        if key in SCIENCE_COST and key not in scores:
            scores[key] = (.2, "Objectif civil restant dans les réglages de recherche.")
    return scores


def science(planets: list[Planet], tech: dict, activity: Activity, budgets: dict) -> tuple[Planet | None, Advice | None]:
    if activity.science_end:
        return None, None
    if activity.priority_lab:
        if activity.research_planet and activity.research_planet != activity.priority_lab:
            return None, None
        site = next((p for p in planets if p.name == activity.priority_lab), None)
        order = site.priority if site else None
        if (not order or order.domain != "researches" or tech.get(order.item) != order.target - 1
                or missing(order.item, tech | site.buildings)):
            return None, None
        return site, Advice(order.item, order.target, "Ordre ponctuel du compte.", *site.quote(order.item, order.target - 1))
    scores = _science_options(planets, tech, activity)
    choices = []
    for key, (priority, reason) in scores.items():
        if key not in tech:
            continue
        for p in planets:
            if activity.research_planet and p.name != activity.research_planet:
                continue
            if _exclusive(p) or missing(key, tech | p.buildings):
                continue
            cost, measured = p.quote(key, tech[key])
            funds = budgets[p.name]
            remaining = value(shortages(funds, cost)) / value(cost) if cost.keys() <= funds.keys() else 1.
            choice = Advice(key, tech[key] + 1, reason, cost, measured)
            estimate = forecast(p, tech, funds, choice, empire=planets)
            score = (priority + estimate.efficiency(cost)) / (1 + remaining)
            speed = (p.buildings[LAB], p.buildings.get(MATRIX, 0), p.units.get("scientifique", 0))
            rank = (p.too_small(cost) is None, estimate.hours <= HOURS, score, -remaining, p.name == activity.lab, speed)
            choices.append((rank, p, choice))
    if not choices:
        return None, None
    _, site, choice = max(choices, key=lambda row: row[0])
    return site, choice


def _unknown_count(key: str) -> dict:
    return wait(f"Vérifier la ligne « {LABELS[key]} » dans l’inventaire.", "Effectif inconnu")


def _batch(p: Planet, funds: dict, key: str, quantity: int, why: str) -> Advice | None:
    unit, measured = p.quote(key)
    if not unit.keys() <= funds.keys():
        return None
    affordable = min(floor(funds[k] / amount) for k, amount in unit.items())
    qty = min(quantity, affordable) if affordable else quantity
    if not affordable:
        why = "Lot à prévoir après financement des priorités. " + why
    elif qty < quantity:
        why += " Lot limité par le solde disponible."
    total = {resource: amount * qty for resource, amount in unit.items()}
    return Advice(key, qty, why, total, measured)


def _specialists(p: Planet, tech: dict, funds: dict, lab: bool, works: Advice | None) -> Advice | dict:
    options = [("mineur", 1_000_000, "Augmenter la production locale des trois ressources.")]
    if works:
        options.append(("ingenieur", 500_000, "Raccourcir les prochaines constructions."))
    if lab:
        options.append(("scientifique", 500_000, "Accélérer les prochaines recherches sur cette planète."))
    unknown, choices = None, []
    for key, cap, why in options:
        if missing(key, tech | p.buildings):
            continue
        if key not in p.units:
            unknown = unknown or _unknown_count(key)
            continue
        qty = min(5000, cap - p.units[key])
        if qty <= 0:
            continue
        choice = _batch(p, funds, key, qty, why)
        if not choice:
            unknown = wait("Relever les stocks avant de dimensionner la formation.", "Stock inconnu")
            continue
        estimate = forecast(p, tech, funds, choice, work=works)
        # Sans chantier long connu, un ingénieur reste un repli si les mineurs sont indisponibles.
        useful = key != "ingenieur" or duration(p, works) >= 24 or len(p.objectives) >= 3
        rank = (not shortages(funds, choice.cost), estimate.hours <= HOURS, useful,
                estimate.direct + estimate.potential, -estimate.hours)
        choices.append((rank, choice))
    if choices:
        return max(choices, key=lambda pair: pair[0])[1]
    return unknown or wait("Aucun besoin confirmé. Vérifier les effectifs et les prérequis de formation.", "En réserve")


def _in_progress(jobs: list[dict], end: float | None, estimated: bool, status: str, following: dict) -> dict:
    """Isoler la suite indicative du budget et des ordres exécutables."""
    def describe(job: dict) -> dict:
        return {"id": job["id"], "label": LABELS[job["id"]], "target": job.get("target")}

    current = jobs[0] if jobs else {}
    row = wait("La suite sera recalculée après relecture du jeu.", status, current.get("until", end))
    row["current"] = describe(current) if current else None
    row["estimated"] = estimated
    row["next"] = describe(jobs[1]) if len(jobs) > 1 else describe(following) if following.get("id") else None
    if not row["next"]:
        row["reason"] = following.get("reason") or "Suite à déterminer au prochain relevé."
    return row


def _after_training(p: Planet) -> Planet:
    future = replace(p, training=False, units=p.units.copy(), troops=p.troops.copy())
    if not p.training_jobs:
        return future
    job = p.training_jobs[0]
    key, quantity = job["id"], job.get("target")
    if not quantity or key not in future.units:
        return future
    future.units[key] += quantity
    if key in future.troops:
        needed, why = future.troops.pop(key)
        if needed > quantity:
            future.troops = {key: (needed - quantity, why)} | future.troops
    return future


def army(p: Planet, tech: dict, funds: dict, lab: bool, works: Advice | None) -> dict:
    if p.training:
        following = army(_after_training(p), tech, funds, lab, works)
        return _in_progress(p.training_jobs, p.training_end, p.training_estimated, "Formation en cours", following)
    if p.returning:
        return wait("Attendre les retours des expéditions avant de remplacer les effectifs absents.", "Retour attendu")
    if p.unknown_unit:
        return _unknown_count(p.unknown_unit)
    if not p.units:
        return wait("Relire l’inventaire pour connaître les effectifs présents.", "Effectifs inconnus")
    if p.troops:
        key, (quantity, why) = next(iter(p.troops.items()))
        needed = missing(key, tech | p.buildings)
        if needed:
            requirements = ", ".join(f"{LABELS[k]} {n}" for k, n in needed.items())
            return wait(f"{LABELS[key]} requiert {requirements}.", "Prérequis")
        choice = _batch(p, funds, key, quantity, why)
        if not choice:
            return wait("Relever les stocks avant de dimensionner la formation.", "Stock inconnu")
    else:
        choice = _specialists(p, tech, funds, lab, works)
        if isinstance(choice, dict):
            return choice
    status = "Épargner" if shortages(funds, choice.cost) else ""
    return choice.show(funds, status=status) | forecast(p, tech, funds, choice, work=works).display()


def _exclusive(p: Planet) -> bool:
    # Un ordre de construction reste prioritaire à la libération du chantier uniquement.
    return bool(p.priority and not (p.priority.domain == "constructions" and (p.building_end or p.pending)))


def _hold(p: Planet) -> dict:
    if p.priority:
        return wait(f"Priorité à {LABELS[p.priority.item]}. Vérifier le niveau et les prérequis.", "Réservé")
    return wait("Relever les niveaux des mines, des centrales et des bâtiments requis.")


def _after_building(p: Planet) -> Planet:
    future = replace(p, building_end=None, pending=False, buildings=p.buildings.copy())
    if p.building_jobs:
        job = p.building_jobs[0]
        key = job["id"]
        if key in p.buildings:
            future.buildings[key] = job.get("target") or p.buildings[key] + 1
            if p.reserved == key:
                future.reserved = ""
            if p.priority and p.priority.item == key and p.priority.target <= future.buildings[key]:
                future.priority = None
    return future


def _construction_plans(planets: list[Planet], tech: dict, activity: Activity, site: str) -> tuple[dict, dict, dict]:
    best = max(planets, key=lambda p: p.buildings.get(LAB, -1), default=None)
    projects, rows, budgets = {}, {}, {}
    for p in planets:
        budgets[p.name] = p.stock
        busy = bool(p.building_end or p.pending)
        future = _after_building(p) if busy else p
        develop_lab = (p.name == site if site else p is best) and future.buildings.get(LAB, 0) < 3 and bool(tech)
        project = building(future, tech, develop_lab)
        if project:
            projects[p.name] = project
        if busy:
            following = project.show(p.stock) if project else _hold(p)
            rows[p.name] = _in_progress(p.building_jobs, p.building_end, p.building_estimated,
                                        "Construction en cours", following)
        elif not project:
            rows[p.name] = _hold(p)
        else:
            rows[p.name] = project.show(p.stock) | forecast(p, tech, p.stock, project).display()
            if activity.reserves("constructions", p.name):
                budgets[p.name] = subtract(p.stock, project.cost)
    return projects, rows, budgets


def _study(planets: list[Planet], tech: dict, activity: Activity, budgets: dict) -> dict:
    if activity.science_end:
        return wait("Attendre la fin de la recherche commune.", "En recherche", activity.science_end)
    lab, research = science(planets, tech, activity, budgets)
    if not research or not lab:
        if activity.research_planet:
            return wait(f"Vérifier {activity.research_planet}, son laboratoire et les prérequis civils.",
                        "Laboratoire à vérifier")
        reason = "Relever les technologies du compte." if not tech else "Vérifier le Centre de Recherche et les prérequis civils."
        return wait(reason, "Inventaire incomplet" if not tech else "Prérequis")
    stock = budgets[lab.name]
    blocked = lab.too_small(research.cost)
    study = research.show(stock, status="Stockage à vérifier" if blocked else "") | {"planet": lab.name}
    if blocked:
        study["reason"] += f" Vérifier la capacité du bâtiment {LABELS[STORAGE[blocked][0]]}."
    return study | forecast(lab, tech, stock, research, empire=planets).display()


def advise(planets: list[Planet], tech: dict, activity: Activity) -> dict:
    site = activity.research_planet or activity.priority_lab
    projects, buildings, budgets = _construction_plans(planets, tech, activity, site)
    rows = []
    for p in planets:
        reserve = activity.reserves("constructions", p.name)
        project = projects.get(p.name)
        if not p.training and _exclusive(p) and (p.priority.domain != "populations" or not p.troops):
            recruitment = _hold(p)
        elif not p.training and (not p.buildings or (not p.priority and reserve and not project and not (p.pending or p.building_end))):
            recruitment = wait("Relever l’inventaire avant d’engager les ressources de cette planète.")
        else:
            lab = p.name == (site or activity.lab) and activity.reserves("researches", p.name)
            recruitment = army(p, tech, budgets[p.name], lab, project)
        if activity.reserves("populations", p.name):
            budgets[p.name] = subtract(budgets[p.name], recruitment.get("cost", {}))
        rows.append({"name": p.name, "stock": p.stock, "building": buildings[p.name], "army": recruitment})
    return {"research": _study(planets, tech, activity, budgets), "planets": rows}

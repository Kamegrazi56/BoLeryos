"""Quêtes quotidiennes : tous les types de quêtes du jeu, et ceux que le bot sait remplir avec ses propres fonctionnalités.

La liste vient du code public du jeu (textes français, `missionsPage.dailyQuests.catalog`, relevé du 11/12/2026) : 36 types,
bien plus que les quelques cartes affichées à la fois. Le jeu peut en ajouter ; une quête inconnue est traitée comme « hors du bot ».
Le titre affiché sur une carte est « <intitulé> : <valeur> » (ou « <intitulé> de <valeur> »), donc on reconnaît une quête par le
début de son titre. Seuls les types dont le lien avec une fonctionnalité du bot est certain ont des `features` ; les autres
(attaques, pillage, recyclage PvE/PvP, échanges, dépenses, objets, appareils, défenses…) ne sont jamais remplis par le bot.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class QuestType:
    key: str  # clé du jeu (`quest_key`)
    title: str  # intitulé français affiché sur la carte, avant « : valeur »
    category: str  # regroupement pour l'affichage dans les réglages
    features: tuple[str, ...]  # il suffit qu'une de ces fonctionnalités du bot soit activée ; vide : le bot ne sait pas la remplir
    exploration_method: str | None = None  # « PILLARS » ou « FLEET » : l'exploration du bot doit utiliser ce moyen


QUEST_TYPES: tuple[QuestType, ...] = (
    QuestType('alliance_technology_donations', 'Faire don de technologies d’alliance', 'Alliance', ('alliance_tokens',), None),
    QuestType('destroy_pve_value', 'Détruire en PvE', 'Combat', (), None),
    QuestType('destroy_pvp_value', 'Détruire en PvP', 'Combat', (), None),
    QuestType('finish_buildings', 'Terminer des bâtiments', 'Constructions et recherches', ('constructions',), None),
    QuestType('finish_excavation_hours', 'Terminer des fouilles pour cumuler', 'Fouilles', ('excavations',), None),
    QuestType('finish_excavations', 'Terminer des fouilles', 'Fouilles', ('excavations',), None),
    QuestType('finish_exploration_hours', 'Terminer des explorations pour cumuler', 'Explorations', ('explorations',), None),
    QuestType('finish_explorations_all', 'Terminer des explorations de tout type', 'Explorations', ('explorations',), None),
    QuestType('finish_explorations_fleet', 'Terminer des explorations de flotte', 'Explorations', ('explorations',), 'FLEET'),
    QuestType('finish_explorations_pillars', 'Terminer des explorations des Piliers', 'Explorations', ('explorations',), 'PILLARS'),
    QuestType('finish_federation_market_exchanges', 'Terminer des échanges au marché de la Fédération', 'Échanges', (), None),
    QuestType('finish_mining_operations', 'Terminer des forages orbitaux jusqu’à soute pleine ou épuisement de la planète', 'Forages', ('minings',), None),
    QuestType('finish_technologies', 'Terminer des technologies', 'Constructions et recherches', ('researches',), None),
    QuestType('finish_vellambre_exchanges', 'Terminer des échanges avec le Comptoir Vellambre', 'Échanges', (), None),
    QuestType('gain_building_points', 'Augmenter vos points de bâtiments', 'Points', ('constructions',), None),
    QuestType('gain_defense_points', 'Augmenter vos points de défense', 'Points', (), None),
    QuestType('gain_device_points', 'Augmenter vos points d’appareils spécialisés', 'Points', (), None),
    QuestType('gain_exploration_value_all', 'Obtenir des gains en exploration, tous types confondus', 'Explorations', ('explorations',), None),
    QuestType('gain_exploration_value_fleet', 'Obtenir des gains en exploration de flotte', 'Explorations', ('explorations',), 'FLEET'),
    QuestType('gain_exploration_value_pillars', 'Obtenir des gains en exploration des Piliers', 'Explorations', ('explorations',), 'PILLARS'),
    QuestType('gain_population_points', 'Augmenter vos points de population / d’armée', 'Points', ('populations',), None),
    QuestType('gain_ship_component_points', 'Augmenter vos points de vaisseaux / de composants', 'Points', (), None),
    QuestType('gain_technology_points', 'Augmenter vos points de technologies', 'Points', ('researches',), None),
    QuestType('loot_pve_value', 'Piller en PvE', 'Combat', (), None),
    QuestType('loot_pvp_value', 'Piller en PvP', 'Combat', (), None),
    QuestType('perform_pve_attacks', 'Mener des attaques PvE', 'Combat', (), None),
    QuestType('perform_pvp_attacks', 'Mener des attaques PvP', 'Combat', (), None),
    QuestType('produce_defenses', 'Produire des défenses', 'Production', (), None),
    QuestType('produce_population_units', 'Produire de la population / des unités', 'Production', ('populations',), None),
    QuestType('produce_ships_components', 'Produire des vaisseaux / des composants', 'Production', (), None),
    QuestType('produce_special_devices', 'Produire des appareils spécialisés', 'Production', (), None),
    QuestType('recycle_pve_value', 'Recycler en PvE', 'Combat', (), None),
    QuestType('recycle_pvp_value', 'Recycler en PvP', 'Combat', (), None),
    QuestType('spend_astrium', 'Dépenser de l’Astrium', 'Dépenses et objets', (), None),
    QuestType('spend_echos', 'Dépenser des Échos', 'Dépenses et objets', (), None),
    QuestType('use_inventory_items', 'Utiliser des objets d’inventaire', 'Dépenses et objets', (), None),
)


# Gains de base par couleur (wiki public du jeu, question « Quelles sont les récompenses des quêtes journalières ? », 11/12/2026) :
# (couleur, XP de faction, Échos, durée en heures après l'acceptation). Le même barème pour tous les types.
LEVELS: tuple[tuple[str, int, int, int], ...] = (("Vert", 200, 1, 2), ("Bleu", 400, 2, 4), ("Violet", 700, 3, 8))


_POINTS = {"Vert": "2 %", "Bleu": "4 %", "Violet": "6 %"}  # « Augmenter vos points » : le même pourcentage pour toutes les catégories
_PRODUCE = {"Vert": "500", "Bleu": "2 000", "Violet": "5 000"}  # production de défenses, de population, de vaisseaux/composants, d'appareils (le joueur, 15/12 : mêmes objectifs pour les quatre)
_VALUE_PCT = {"Vert": "pour 0,5 % de vos points en valeur de Fer", "Bleu": "pour 1,5 % de vos points en valeur de Fer",
              "Violet": "pour 3 % de vos points en valeur de Fer"}  # détruire / piller / recycler en PvE et en PvP (liste du joueur, 15/12, d'après d'autres joueurs)
_EXPLORATION_GAINS = {"Vert": "pour 0,125 % de vos points en valeur de Fer", "Bleu": "pour 0,25 % de vos points en valeur de Fer",
                      "Violet": "pour 0,625 % de vos points en valeur de Fer"}
_EXPLORATION_COUNT = {"Vert": "5", "Bleu": "10", "Violet": "20"}
_ATTACKS = {"Vert": "3", "Bleu": "6", "Violet": "9"}

# Objectifs indiqués par le joueur le 12/12/2026, « à vérifier lorsque les missions apparaîtront » : couleur → objectif tel qu'écrit
# sur une carte. Ils ne viennent pas du jeu et ne sont jamais utilisés pour décider : ils servent d'aide à la lecture, avec un statut
# (`declared_view`) qui dit si un relevé réel les confirme. Les autres types ne sont pas renseignés (le joueur ne les connaît pas).
DECLARED_OBJECTIVES: dict[str, dict[str, str]] = {
    "alliance_technology_donations": {"Violet": "9"},
    "spend_echos": {"Bleu": "50"},
    "produce_defenses": _PRODUCE,
    "produce_population_units": _PRODUCE,
    "produce_ships_components": _PRODUCE,
    "produce_special_devices": _PRODUCE,
    "gain_building_points": _POINTS,
    "gain_technology_points": _POINTS,
    "gain_population_points": _POINTS,
    "gain_ship_component_points": _POINTS,
    "gain_defense_points": _POINTS,
    "gain_device_points": _POINTS,
    "finish_mining_operations": {"Bleu": "4"},
    "finish_excavation_hours": {"Bleu": "48 h"},  # le joueur avait indiqué 46 h ; 48 h vu sur Asterion le 12/12, corrigé avec son accord
    "finish_excavations": {"Violet": "12"},
    # Liste du joueur du 15/12/2026 (vue par d'autres joueurs, pas encore tous vus par le bot) : le texte « indiqué par vous » disparaît d'un niveau
    # dès que le jeu le confirme ; les niveaux non vus gardent leur texte jusqu'à ce que le bot les voie.
    "destroy_pve_value": _VALUE_PCT, "destroy_pvp_value": _VALUE_PCT, "loot_pve_value": _VALUE_PCT, "loot_pvp_value": _VALUE_PCT,
    "recycle_pve_value": _VALUE_PCT, "recycle_pvp_value": _VALUE_PCT,
    "perform_pve_attacks": _ATTACKS, "perform_pvp_attacks": _ATTACKS,
    "finish_buildings": {"Vert": "5", "Bleu": "15", "Violet": "30"},
    "finish_technologies": {"Vert": "1", "Bleu": "3", "Violet": "5"},
    "finish_explorations_fleet": _EXPLORATION_COUNT, "finish_explorations_pillars": _EXPLORATION_COUNT,
    "gain_exploration_value_all": _EXPLORATION_GAINS, "gain_exploration_value_fleet": _EXPLORATION_GAINS,
    "gain_exploration_value_pillars": _EXPLORATION_GAINS,
}


# Nature de l'objectif de chaque type, lue dans le code des pages du jeu (unité et mode de cible de `daily_quest.<type>`, 11/12/2026).
_PERCENT_POINTS = {"gain_building_points", "gain_technology_points", "gain_population_points", "gain_ship_component_points",
                   "gain_defense_points", "gain_device_points"}
_PERCENT_VALUE = {"gain_exploration_value_all", "gain_exploration_value_pillars", "gain_exploration_value_fleet", "loot_pve_value",
                  "loot_pvp_value", "recycle_pve_value", "recycle_pvp_value", "destroy_pve_value", "destroy_pvp_value"}
_HOURS = {"finish_exploration_hours", "finish_excavation_hours"}


def nature_of(key: str) -> str:
    """Ce que le joueur doit atteindre : un nombre, des heures cumulées, des Échos ou de l'Astrium à dépenser, un pourcentage."""
    if key in _PERCENT_POINTS:
        return "un pourcentage de vos points (dans la catégorie)"
    if key in _PERCENT_VALUE:
        return "un pourcentage de votre valeur totale (en équivalent Fer)"
    if key in _HOURS:
        return "des heures cumulées"
    if key == "spend_echos":
        return "des Échos à dépenser"
    if key == "spend_astrium":
        return "de l'Astrium à dépenser"
    return "un nombre (d'actions ou d'éléments)"


def _number(text: str) -> str:
    """Le premier nombre d'un objectif (« 5 000 » → 5000, « de 0,25 % » → 0.25) : ce qui permet de comparer deux écritures."""
    found = re.search(r"\d+(?:[.,]\d+)?", re.sub(r"\s", "", text))
    return found.group(0).replace(",", ".") if found else ""


def declared_view(seen: dict) -> dict[str, dict[str, dict[str, str]]]:
    """Pour chaque objectif indiqué par le joueur : `{type: {couleur: {"objective", "status"}}}`. Statut : « confirmé » (une carte vue a le
    même nombre), « différent » (des cartes de ce niveau ont été vues, aucune n'a ce nombre) ou « à vérifier » (aucune carte vue)."""
    xp_of = {name: xp for name, xp, _, _ in LEVELS}
    out: dict[str, dict[str, dict[str, str]]] = {}
    for key, by_color in DECLARED_OBJECTIVES.items():
        for color, objective in by_color.items():
            vus = seen.get(key, {}).get(str(xp_of[color]), {}).get("objectives", [])
            wanted = _number(objective)
            status = "à vérifier" if not vus else "confirmé" if any(_number(v) == wanted for v in vus) else "différent"
            out.setdefault(key, {})[color] = {"objective": objective, "status": status}
    return out


# Types dont l'objectif est un pourcentage (de vos points, ou de votre valeur totale en Fer) : une fois la carte acceptée, le jeu remplace le
# pourcentage par la valeur qu'il a calculée (vu sur Kael : « de 4 % » devient « 8 922 »). Seule l'écriture avec « % » est l'objectif du niveau.
PERCENT_KEYS = frozenset(t.key for t in QUEST_TYPES if t.key.startswith("gain_") or t.key.endswith(("_pve_value", "_pvp_value")))


# Gains en pourcentage de la valeur totale (exploration) : le résultat dépend du hasard (butin des explorations). Jusqu'au 15/12/2026 ils n'étaient
# jamais acceptés ; à la demande du joueur, ils le sont maintenant seulement s'il reste au moins EXPLORATION_GAINS_MIN_QUOTA du quota quotidien
# d'explorations (en début de journée : beaucoup d'explorations restent à lancer, donc beaucoup de chances d'atteindre le gain).
EXPLORATION_GAINS = frozenset({"gain_exploration_value_all", "gain_exploration_value_pillars", "gain_exploration_value_fleet"})
EXPLORATION_GAINS_MIN_QUOTA = 0.75
# Les anciennes cases « Accepter » ne doivent pas engager le joueur sur un chantier devenu manuel.
NEVER_ACCEPTED = frozenset({"gain_ship_component_points", "produce_ships_components"})


def _norm(text: str) -> str:
    return " ".join(text.replace("'", "’").split()).casefold()


# Du plus long au plus court : « Terminer des fouilles pour cumuler » doit passer avant « Terminer des fouilles ».
_BY_PREFIX = sorted(((_norm(t.title), t) for t in QUEST_TYPES), key=lambda item: len(item[0]), reverse=True)


def kind_of(title: str) -> QuestType | None:
    """Le type d'une quête d'après son titre affiché, ou None si le jeu l'a ajouté depuis le relevé."""
    wanted = _norm(title)
    return next((kind for prefix, kind in _BY_PREFIX if wanted.startswith(prefix)), None)


def doable(title: str, enabled: set[str], method: str) -> bool:
    """Vrai si une fonctionnalité activée du bot fait avancer cette quête (`method` : moyen d'exploration réglé)."""
    kind = kind_of(title)
    if kind is None or not enabled.intersection(kind.features):
        return False
    return kind.exploration_method is None or kind.exploration_method == method


def objective_of(title: str) -> str:
    """La partie chiffrée d'un titre de carte (« 100 », « 96 h », « pour 0,5 % de vos points… ») : ce qui change d'un niveau à l'autre."""
    kind = kind_of(title)
    if kind is None:
        return ""
    plain = " ".join(title.replace("\u2019", "'").split())
    rest = plain[len(" ".join(kind.title.replace("\u2019", "'").split())):] if _norm(plain).startswith(_norm(kind.title)) else ""
    return rest.lstrip(" :").strip()

"""Quêtes quotidiennes : quelles quêtes le bot sait remplir, selon ses propres fonctionnalités.

Les intitulés viennent du code public du jeu (textes français, `missionsPage.dailyQuests.catalog`, relevé du 11/12/2026).
Le titre affiché sur une carte est « <intitulé> : <valeur> » (ou « <intitulé> de <valeur> »), donc on reconnaît une quête
par le début de son titre. Seules les quêtes dont le lien avec une fonctionnalité du bot est certain sont listées ; toutes les
autres (attaques, pillage, recyclage PvE/PvP, échanges, dépenses, objets, appareils, défenses…) sont jugées « hors du bot ».
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class QuestKind:
    features: tuple[str, ...]  # il suffit qu'une de ces fonctionnalités soit activée
    exploration_method: str | None = None  # « PILLARS » ou « FLEET » : l'exploration du bot doit utiliser ce moyen


_CATALOG: dict[str, QuestKind] = {
    "Terminer des fouilles pour cumuler": QuestKind(("excavations",)),
    "Terminer des fouilles": QuestKind(("excavations",)),
    "Terminer des forages orbitaux": QuestKind(("minings",)),
    "Terminer des explorations pour cumuler": QuestKind(("explorations",)),
    "Terminer des explorations de tout type": QuestKind(("explorations",)),
    "Terminer des explorations de flotte": QuestKind(("explorations",), "FLEET"),
    "Terminer des explorations des Piliers": QuestKind(("explorations",), "PILLARS"),
    "Obtenir des gains en exploration, tous types": QuestKind(("explorations",)),
    "Obtenir des gains en exploration de flotte": QuestKind(("explorations",), "FLEET"),
    "Obtenir des gains en exploration des Piliers": QuestKind(("explorations",), "PILLARS"),
    "Terminer des bâtiments": QuestKind(("constructions",)),
    "Augmenter vos points de bâtiments": QuestKind(("constructions",)),
    "Terminer des technologies": QuestKind(("researches",)),
    "Augmenter vos points de technologies": QuestKind(("researches",)),
    "Produire de la population": QuestKind(("populations",)),
    "Augmenter vos points de population": QuestKind(("populations",)),
    "Produire des vaisseaux": QuestKind(("ships", "components")),
    "Augmenter vos points de vaisseaux": QuestKind(("ships", "components")),
    "Faire don de technologies d’alliance": QuestKind(("alliance_tokens",)),
}

# Du plus long au plus court : « Terminer des fouilles pour cumuler » doit passer avant « Terminer des fouilles ».
_ORDERED = sorted(_CATALOG, key=len, reverse=True)


def _norm(text: str) -> str:
    return " ".join(text.replace("'", "’").split()).casefold()


_BY_PREFIX = [(_norm(name), kind) for name, kind in ((n, _CATALOG[n]) for n in _ORDERED)]


def kind_of(title: str) -> QuestKind | None:
    """La catégorie d'une quête d'après son titre affiché, ou None si le bot ne sait pas la remplir."""
    wanted = _norm(title)
    return next((kind for prefix, kind in _BY_PREFIX if wanted.startswith(prefix)), None)


def doable(title: str, enabled: set[str], method: str) -> bool:
    """Vrai si une fonctionnalité activée du bot fait avancer cette quête (`method` : moyen d'exploration réglé)."""
    kind = kind_of(title)
    if kind is None or not enabled.intersection(kind.features):
        return False
    return kind.exploration_method is None or kind.exploration_method == method

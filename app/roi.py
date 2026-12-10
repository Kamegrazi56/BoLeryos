"""ROI des lancements de construction : ce qu'un niveau de plus coûte, ce qu'il rapporte, et en combien de temps il se rembourse.

Seules les trois constructions qui produisent des ressources ont un gain mesurable : Mine de Fer, Extracteur de Cristal et
Synthétiseur d'Éther. Les autres bâtiments (hangars, usines, casernes…) n'augmentent aucune production : ils n'ont pas de ROI ici.

Les formules viennent du code public du jeu (relevé du 10/12/2026, fiche de chaque bâtiment) :
  production par heure = base × niveau × 1,1^niveau × palier, avec palier = 1,25 à chaque niveau 20, 30, 40 et 50 franchi ;
  énergie consommée par heure = coefficient × niveau × 1,1^niveau ;
  recherche d'extraction : +8 % de production par niveau.
Équivalent Fer d'une ressource (même code) : Fer 1, Cristal 1,5, Éther 3. Le coût vient de la carte du jeu (il tient déjà compte
des réductions du joueur) ; le gain est calculé : le multiplicateur de production de l'univers et le bonus de faction ne se lisent
nulle part dans le jeu, ils ne sont donc pas comptés.
Ce module ne lit rien dans le jeu : la lecture est dans roi_reader.py.
"""

from __future__ import annotations

from dataclasses import dataclass

FER_EQUIVALENT: dict[str, float] = {"fer": 1.0, "cristal": 1.5, "ether": 3.0}
GROWTH = 1.1
TIER_LEVELS = (20, 30, 40, 50)
TIER_FACTOR = 1.25
RESEARCH_BONUS_PER_LEVEL = 0.08


@dataclass(frozen=True)
class Producer:
    building: str  # identifiant du bâtiment dans le bot (voir constructions.BUILDINGS)
    resource: str  # « fer », « cristal » ou « ether »
    base: float  # production de base par niveau et par heure
    energy: float  # énergie consommée par niveau et par heure
    research: str  # identifiant de la recherche qui augmente cette production (voir researches.RESEARCHES)


PRODUCERS: tuple[Producer, ...] = (
    Producer("mine-de-fer", "fer", 33.0, 11.0, "extraction-du-fer"),
    Producer("extracteur-de-cristal", "cristal", 22.0, 11.0, "extraction-cristalline"),
    Producer("synthetiseur-d-ether", "ether", 12.1, 22.0, "raffinement-de-l-ether"),
)
PRODUCER_IDS = {p.building: p for p in PRODUCERS}


def tier(level: int) -> float:
    """Bonus de palier : ×1,25 pour chaque seuil (20, 30, 40, 50) atteint."""
    return TIER_FACTOR ** sum(1 for t in TIER_LEVELS if level >= t)


def production(producer: Producer, level: int) -> float:
    """Production par heure d'un bâtiment à ce niveau, avant le bonus de recherche."""
    if level <= 0:
        return 0.0
    return producer.base * level * GROWTH**level * tier(level)


def energy_use(producer: Producer, level: int) -> float:
    return 0.0 if level <= 0 else producer.energy * level * GROWTH**level


def fer_value(amounts: dict[str, float | None]) -> float | None:
    """Valeur en équivalent Fer d'un coût ; None si une ressource citée n'a pas de montant lisible."""
    total = 0.0
    for resource, amount in amounts.items():
        if amount is None or resource not in FER_EQUIVALENT:
            return None
        total += amount * FER_EQUIVALENT[resource]
    return total


def research_multiplier(producer: Producer, researches: dict[str, int]) -> float:
    return 1.0 + RESEARCH_BONUS_PER_LEVEL * max(0, int(researches.get(producer.research, 0) or 0))


def row_for(planet: str, producer: Producer, card: dict, researches: dict[str, int]) -> dict | None:
    """Une ligne du tableau : passer ce bâtiment de `level` à `level + 1` sur cette planète. None si la carte est inexploitable."""
    level = card.get("level")
    if not isinstance(level, int) or level < 0:
        return None
    level += int(card.get("pending") or 0)  # des niveaux déjà en file : le prochain lancement part de là
    cost = fer_value(card.get("costs") or {})
    if not cost or cost <= 0:
        return None
    bonus = research_multiplier(producer, researches)
    gain = (production(producer, level + 1) - production(producer, level)) * bonus * FER_EQUIVALENT[producer.resource]
    if gain <= 0:
        return None
    return {
        "planet": planet, "building": producer.building, "level": level, "next_level": level + 1, "resource": producer.resource,
        "costs": dict(card.get("costs") or {}), "cost_fer": cost, "gain_fer_per_hour": gain,
        "payback_hours": cost / gain, "energy_extra": energy_use(producer, level + 1) - energy_use(producer, level),
        "duration_s": card.get("duration_s"),
    }


def build_rows(planets: dict[str, dict], researches: dict[str, int]) -> list[dict]:
    """Toutes les lignes lisibles, de la plus vite remboursée à la plus lente. `planets` : {planète: {bâtiment: carte}}."""
    rows = []
    for planet, cards in planets.items():
        for building, card in cards.items():
            producer = PRODUCER_IDS.get(building)
            row = row_for(planet, producer, card, researches) if producer else None
            if row:
                rows.append(row)
    return sorted(rows, key=lambda r: r["payback_hours"])

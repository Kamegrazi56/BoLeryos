"""Évènement de Fouilles (« Appel des profondeurs », GRAZI-289) : le bot choisit seul la durée de chaque Fouille.

Ce que dit le code public du jeu (relevé du 16/12/2026) :
  - l'évènement a l'archétype `excavation_event` ; ses missions portent `match_manifest.source = "excavation_event"`, une portée
    `scope` (« solo » ou « alliance ») et une famille (`family`, ou `metric` : `completed_by_duration` + `durationHours`,
    `completed_with_hero` + `heroId = "mira_venn"`, `completed_hours`…) ; 9 familles, 5 paliers chacune ;
  - chaque mission a `progress`, `target_value`, `completed` ; l'évènement a `starts_at` et `ends_at` (millisecondes) ;
  - le jeu garde la liste des évènements dans la mémoire de l'onglet (`sessionStorage`, clé
    `aleryos:runtime-events-cache:v1`, avec `fetchedAt`) : le bot la lit sans cliquer.

Choix du joueur (16/12/2026) : Kael seulement ; d'abord finir les objectifs Solo de nombre de Fouilles par durée (3, 6, 12,
24 h) et ceux avec Mira ; ensuite, faire le plus d'heures possible. Les présences hostiles ne sont pas gérées.

Règles de choix (fonctions pures, sans accès au jeu) :
  - une Fouille doit finir avant la fin de l'évènement (avec une marge) ; sinon le choix revient aux réglages habituels ;
  - la Fouille avec Mira : la plus courte tant qu'il reste des Fouilles avec Mira à faire (chacune compte) ;
  - les autres : « le palier le plus proche d'abord » (demande du 18/12/2026 : réussir le plus de missions) : la durée dont le
    prochain palier coûte le moins d'heures (Fouilles manquantes jusqu'au palier × durée) ; chaque palier est une mission ;
  - aucun objectif de durée lisible pendant l'évènement : les durées tournent d'une Fouille à l'autre (3, 6, 12, 24 h) ;
  - jamais une durée qui finirait pendant le sommeil du bot en laissant la place vide plus de 2 h avant le réveil : parmi les
    autres (finir avant le coucher, ou près du réveil), le palier le plus proche ; sinon la durée qui finit le plus près du
    réveil (un objectif court attend le jour) ;
  - tous les objectifs faits : la plus longue durée qui finit avant la fin de l'évènement (le plus d'heures, le moins de relances).

Évènement suivi (demande du joueur, 17/12/2026, pour réutiliser la fonction aux prochains évènements) : le bot ne suit que
l'évènement trouvé par le bouton manuel « Rechercher l'évènement » (il ouvre la page Missions et retient le prochain évènement de
Fouilles : identifiant, nom, ouverture, fin). Ses passages relisent seulement la mémoire du jeu, sans clic, et n'ouvrent la page
Missions que pendant cet évènement, pour rafraîchir la progression.

Avant l'ouverture (demande du joueur, 17/12/2026) : une Fouille qui se termine après l'ouverture compte pour l'évènement. Dans
les 24 h qui précèdent l'ouverture, les Fouilles partent donc en 24 h (elles finissent après l'ouverture et comptent dès le
début) ; la Fouille avec Mira prend la plus courte durée qui finit après l'ouverture (elle est libre plus tôt pour la suivante).
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Europe/Paris")  # comme planning.TIMEZONE (évite une importation circulaire)
ARCHETYPE = "excavation_event"
CACHE_KEY = "aleryos:runtime-events-cache:v1"
MIRA = "mira"  # famille « Fouilles avec Mira »
MIRA_HERO_ID = "mira_venn"
DURATIONS = (3, 6, 12, 24)  # heures, comme excavations.DURATIONS
END_MARGIN_SECONDS = 60 * 60  # une Fouille peut être retardée (« Retard ») : elle doit finir 1 h avant la fin de l'évènement
NIGHT_IDLE_SECONDS = 2 * 3600  # la nuit, une place peut rester vide au plus 2 h avant le réveil
PRE_WINDOW_SECONDS = 24 * 3600  # avant l'ouverture : une Fouille de 24 h lancée dans ce délai finit après l'ouverture
PRE_MARGIN_SECONDS = 15 * 60  # elle doit finir au moins 15 min après l'ouverture
DEFAULT_MIRA_CUT = 0.1  # réduction de Mira supposée (par prudence) tant que le bot ne l'a pas mesurée
STALE_SECONDS = 20 * 60  # au-delà, la progression lue est trop ancienne : le bot ouvre la page Missions pour la rafraîchir

def after_event_night(at: float, event: dict) -> float:
    """Pendant l'évènement, une place libérée entre minuit et 6 h attend le matin (heure de Paris)."""
    if not (event.get("starts_at") or 0) <= at < (event.get("ends_at") or 0):
        return at
    local = datetime.fromtimestamp(at, TIMEZONE)
    if local.hour >= 6:
        return at
    return min(local.replace(hour=6, minute=0, second=0, microsecond=0).timestamp(), event["ends_at"])


def next_event_sleep(at: float, other: tuple[float, float] | None) -> tuple[float, float]:
    """La première pause à venir, prolongée si le planning et le repos nocturne se chevauchent."""
    midnight = datetime.fromtimestamp(at, TIMEZONE).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    night = (midnight.timestamp(), midnight.replace(hour=6).timestamp())
    if not other:
        return night
    first, second = sorted((night, other))
    return (first[0], max(first[1], second[1])) if second[0] <= first[1] else first


# Copie compacte de la mémoire du jeu : seulement ce dont le choix a besoin (aucun jeton, aucune donnée de compte).
READ_JS = """(key) => {
  let raw = null;
  try { raw = JSON.parse(window.sessionStorage.getItem(key) || 'null'); } catch (e) { return { fetched_at: null, entries: [], error: 'illisible' }; }
  if (!raw || !Array.isArray(raw.entries)) return { fetched_at: null, entries: [] };
  const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : {});
  return {
    fetched_at: typeof raw.fetchedAt === 'number' ? raw.fetchedAt : null,
    entries: raw.entries.map((e) => {
      const ev = obj(obj(e).event);
      const rules = obj(ev.rules_manifest);
      return {
        id: ev.id ?? null, title: typeof ev.title === 'string' ? ev.title : '',
        archetype: rules.eventArchetype ?? rules.event_archetype ?? null,
        starts_at: ev.starts_at ?? null, ends_at: ev.ends_at ?? null, availability: obj(e).availability ?? null,
        missions: Array.isArray(obj(e).missions) ? e.missions.map((m) => ({
          manifest: obj(obj(m).match_manifest), progress: obj(m).progress ?? obj(m).progress_value ?? null,
          target: obj(m).target_value ?? null, completed: obj(m).completed === true })) : [],
      };
    }),
  };
}"""


def duration_family(hours: int) -> str:
    return f"duration_{hours}h"


GOAL_FAMILIES = (*(duration_family(d) for d in DURATIONS), MIRA)


def family_of(manifest: dict) -> str | None:
    """Famille d'une mission de l'évènement, comme le jeu la calcule (`family`, sinon déduite de `metric`)."""
    if not isinstance(manifest, dict) or manifest.get("source") != ARCHETYPE:
        return None
    family = manifest.get("family")
    if isinstance(family, str) and family:
        return family
    metric = manifest.get("metric")
    if metric == "completed_by_duration":
        hours = _number(manifest.get("durationHours", manifest.get("duration_hours")))
        return duration_family(int(hours)) if hours in DURATIONS else None
    hero = manifest.get("heroId", manifest.get("hero_id"))
    if metric == "completed_with_hero" and hero == MIRA_HERO_ID:
        return MIRA
    named = {"completed_hours": "cumulative_hours", "rare_resources": "rare_resources", "fragments": "fragments",
             "faction_experience": "faction_experience"}
    return named.get(metric) if isinstance(metric, str) else None


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def epoch_seconds(value) -> float | None:
    """Heure du jeu (millisecondes, secondes ou texte ISO) → secondes depuis 1970. None : illisible."""
    number = _number(value)
    if number is not None:
        return number / 1000 if number > 1e11 else number
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _is_running(entry: dict, now: float) -> bool:
    starts, ends = epoch_seconds(entry.get("starts_at")), epoch_seconds(entry.get("ends_at"))
    if ends is None or ends <= now:
        return False
    if entry.get("availability") is not None:
        return entry["availability"] == "active"
    return starts is not None and starts <= now


def _families(missions: list) -> dict[str, dict]:
    """Objectifs Solo par famille : progression lue et objectif final (le plus haut palier)."""
    out: dict[str, dict] = {}
    for mission in missions:
        manifest = mission.get("manifest") if isinstance(mission, dict) else None
        family = family_of(manifest or {})
        if family is None or (manifest or {}).get("scope") != "solo":
            continue
        progress, target = _number(mission.get("progress")) or 0.0, _number(mission.get("target"))
        if target is None:
            continue
        row = out.setdefault(family, {"progress": 0.0, "goal": 0.0, "tiers": 0, "done": 0, "targets": []})
        row["progress"] = max(row["progress"], progress)
        row["goal"] = max(row["goal"], target)
        row["tiers"] += 1
        row["done"] += 1 if mission.get("completed") or progress >= target else 0
        row["targets"] = sorted({*row["targets"], target})
    return out


def _ours(entry, event_id: str | None) -> bool:
    """Une entrée de la mémoire du jeu est un évènement de Fouilles (et celui suivi, quand `event_id` est donné)."""
    return isinstance(entry, dict) and entry.get("archetype") == ARCHETYPE and (event_id is None or entry.get("id") == event_id)


def active_event(cache: dict, now: float, event_id: str | None = None) -> dict | None:
    """L'évènement de Fouilles en cours (celui d'identifiant `event_id` s'il est donné), lu dans la mémoire du jeu.
    None : aucun en cours (ou mémoire vide)."""
    if not isinstance(cache, dict):
        return None
    for entry in cache.get("entries") or []:
        if not _ours(entry, event_id) or not _is_running(entry, now):
            continue
        return {"id": entry.get("id"), "title": entry.get("title") or "", "starts_at": epoch_seconds(entry.get("starts_at")),
                "ends_at": epoch_seconds(entry.get("ends_at")), "fetched_at": epoch_seconds(cache.get("fetched_at")),
                "families": _families(entry.get("missions") or [])}
    return None


def upcoming_event(cache: dict, now: float, event_id: str | None = None) -> dict | None:
    """L'évènement de Fouilles annoncé qui n'a pas encore commencé (le plus proche, ou celui d'identifiant `event_id`). None : aucun."""
    if not isinstance(cache, dict):
        return None
    found = []
    for entry in cache.get("entries") or []:
        if not _ours(entry, event_id):
            continue
        starts, ends = epoch_seconds(entry.get("starts_at")), epoch_seconds(entry.get("ends_at"))
        if starts is not None and starts > now and (ends is None or ends > starts):
            found.append({"id": entry.get("id"), "title": entry.get("title") or "", "starts_at": starts, "ends_at": ends,
                          "fetched_at": epoch_seconds(cache.get("fetched_at")), "families": _families(entry.get("missions") or [])})
    return min(found, key=lambda e: e["starts_at"]) if found else None


def pre_event_duration(mira: bool, now: float, starts_at: float, cut: float | None) -> tuple[int, str] | None:
    """Avant l'ouverture : (durée, raison) d'une Fouille qui finit après l'ouverture et compte donc pour l'évènement.
    None : l'ouverture est trop loin (même 24 h finirait avant), la Fouille part comme réglée."""
    if not now < starts_at <= now + PRE_WINDOW_SECONDS:
        return None
    share = 1 - ((cut if cut is not None else DEFAULT_MIRA_CUT) if mira else 0.0)  # Mira raccourcit la Fouille
    late = [d for d in DURATIONS if now + d * 3600 * share >= starts_at + PRE_MARGIN_SECONDS]
    if not late:
        return None
    if mira:
        return late[0], "avant l'ouverture, Mira finit juste après"
    return late[-1], "avant l'ouverture, compte dès le début"


HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def arrival_at(starts_at: float, hhmm: str | None) -> float:
    """Heure d'arrivée de la première vague (Fouilles de 24 h de la veille), choisie par le joueur : « HH:MM » le jour de
    l'ouverture (heure de Paris). Vide, illisible ou moins de 15 min après l'ouverture : 15 min après l'ouverture."""
    default = starts_at + PRE_MARGIN_SECONDS
    if not isinstance(hhmm, str) or not HHMM.match(hhmm):
        return default
    day = datetime.fromtimestamp(starts_at, TIMEZONE).date()
    hour, minute = (int(x) for x in hhmm.split(":"))
    at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TIMEZONE).timestamp()
    return at if at >= default else default  # avant ouverture + 15 min, la Fouille de 24 h ne compterait pas sûrement


def veille_departure(arrival: float, mira: bool, cut: float | None) -> float:
    """Heure de départ de la Fouille de 24 h de la veille pour qu'elle arrive à l'heure choisie (demande du joueur, 18/12/2026).
    Mira raccourcit la Fouille : elle part un peu plus tard."""
    share = 1 - ((cut if cut is not None else DEFAULT_MIRA_CUT) if mira else 0.0)
    return arrival - 24 * 3600 * share


def approach_duration(now: float, hours: int, departure: float, delay_seconds: float) -> int | None:
    """Avant le départ de la veille, la Fouille doit avoir libéré sa place. Renvoie la durée la plus longue qui finit avant
    (0 : aucune, la place attend le départ), ou None quand la durée prévue convient déjà."""
    if now >= departure or now + hours * 3600 + delay_seconds <= departure:
        return None
    fit = [d for d in DURATIONS if now + d * 3600 + delay_seconds <= departure]
    return fit[-1] if fit else 0


def refresh_due(cache: dict, event: dict | None, now: float) -> bool:
    """Faut-il ouvrir la page Missions pour que le jeu relise ses évènements ? Seulement pendant l'évènement suivi, quand la
    progression lue a plus de 20 min (hors évènement, seul le bouton « Rechercher l'évènement » ouvre la page)."""
    if event is None:
        return False
    fetched = epoch_seconds(cache.get("fetched_at")) if isinstance(cache, dict) else None
    return fetched is None or now - fetched > STALE_SECONDS


def remaining(event: dict, tracked: list[dict]) -> dict[str, int]:
    """Fouilles encore à faire par famille d'objectif (durées et Mira). Les Fouilles du bot lancées pendant l'évènement et qui
    finissent après la lecture du jeu ne sont pas encore comptées par lui : elles sont déduites ici."""
    left = {family: max(0, int(row["goal"] - row["progress"])) for family, row in event["families"].items() if family in GOAL_FAMILIES}
    fetched = event.get("fetched_at") or 0.0
    for entry in tracked:
        if entry.get("event") != event["id"] or entry.get("end", 0) <= fetched:
            continue
        family = duration_family(entry.get("duration"))
        if left.get(family):
            left[family] -= 1
        if entry.get("hero") and left.get(MIRA):
            left[MIRA] -= 1
    return left


def _nearest(pool: list[int], now: float, wake: float) -> int:
    return min(pool, key=lambda d: (abs(now + d * 3600 - wake), d))


def next_tier_cost(family: str, hours: int, left: dict[str, int], targets: dict[str, list] | None) -> float:
    """Heures de Fouilles qu'il faut encore pour valider le prochain palier de `family` (sans paliers connus : l'objectif final)."""
    tiers = sorted((targets or {}).get(family) or [])
    if not tiers:
        return left[family] * hours
    goal = tiers[-1]
    done = goal - left[family]  # progression lue + Fouilles du bot pas encore comptées
    nxt = next((t for t in tiers if t > done), goal)
    return (nxt - done) * hours


def choose_duration(mira: bool, left: dict[str, int], now: float, ends_at: float, sleep: tuple[float, float] | None,
                    delay_seconds: float, margin_seconds: float = END_MARGIN_SECONDS,
                    targets: dict[str, list] | None = None) -> tuple[int, str] | None:
    """(durée en heures, raison) pour une Fouille qui part maintenant. `sleep` : (début de la pause, réveil) du planning ou None ;
    `targets` : paliers de chaque famille (le prochain palier le moins cher passe d'abord).
    None : aucune durée ne finit avant la fin de l'évènement (la Fouille garde ses réglages habituels)."""
    fits = [d for d in DURATIONS if now + d * 3600 + margin_seconds <= ends_at]
    if not fits:
        return None
    wake = sleep[1] if sleep is not None else now

    def idle(d: int) -> bool:
        """La Fouille finirait pendant le sommeil du bot et sa place resterait vide plus de 2 h avant le réveil (vu dans le plan
        prévu de Kael le 18/12/2026 : Fouilles de 6 h lancées le soir, places vides de minuit à 8 h)."""
        end = now + d * 3600
        return sleep is not None and end + delay_seconds >= sleep[0] and end < wake - NIGHT_IDLE_SECONDS

    if mira and left.get(MIRA, 0) > 0:
        return (_nearest(fits, now, wake), "Mira, nuit") if idle(fits[0]) else (fits[0], "objectif Mira")
    needed = [d for d in fits if left.get(duration_family(d), 0) > 0]
    day = [d for d in needed if not idle(d)]  # finissent avant le coucher (relance possible) ou près du réveil
    if day:
        return min(day, key=lambda d: (next_tier_cost(duration_family(d), d, left, targets), d)), "palier le plus proche"
    if needed:
        return _nearest(fits, now, wake), "nuit (objectifs courts gardés pour le jour)"
    return fits[-1], "objectifs faits : le plus d'heures"


def has_duration_goals(event: dict) -> bool:
    """L'évènement lu a des objectifs de nombre de Fouilles par durée (sinon : rotation des durées)."""
    return any(duration_family(d) in (event.get("families") or {}) for d in DURATIONS)


def rotation_duration(index: int) -> int:
    """Sans objectif lisible : chaque Fouille prend une durée différente (Fouille 1 → 3 h, 2 → 6 h, 3 → 12 h, 4 → 24 h, …)."""
    return DURATIONS[index % len(DURATIONS)]


def targets_of(event: dict) -> dict[str, list]:
    return {f: row.get("targets") or [] for f, row in (event.get("families") or {}).items()}


def next_event(cache: dict, now: float) -> dict | None:
    """Recherche manuelle : l'évènement de Fouilles en cours, sinon le prochain annoncé. None : aucun dans la mémoire du jeu."""
    return active_event(cache, now) or upcoming_event(cache, now)


def summary(event: dict, left: dict[str, int]) -> dict:
    """Ce que l'interface affiche : l'évènement, sa fin, et pour chaque objectif suivi « fait / objectif » et le reste."""
    rows = []
    for family in GOAL_FAMILIES:
        row = event["families"].get(family)
        if row:
            rows.append({"family": family, "progress": int(row["progress"]), "goal": int(row["goal"]), "left": left.get(family, 0),
                         "targets": [int(t) for t in row.get("targets") or []]})
    return {"id": event["id"], "title": event["title"], "starts_at": event.get("starts_at"), "ends_at": event["ends_at"],
            "fetched_at": event["fetched_at"], "goals": rows}


def pre_summary(event: dict) -> dict:
    """Ce que le bot retient d'un évènement annoncé, pas encore ouvert : dates et, si le jeu les montre déjà, les paliers."""
    families = event.get("families") or {}
    left = {f: max(0, int(row["goal"] - row["progress"])) for f, row in families.items()}
    return {**summary({**event, "families": families, "fetched_at": event.get("fetched_at")}, left), "fetched_at": None}

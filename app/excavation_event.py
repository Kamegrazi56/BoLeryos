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
  - les autres : la durée dont il reste le plus d'heures à faire (nombre restant × durée) ;
  - la nuit (dernière Fouille avant la pause du planning) : la durée qui finit le plus près du réveil, parmi celles qui ne
    laissent pas la place vide trop longtemps ; un objectif court attend le jour ;
  - tous les objectifs faits : la plus longue durée qui finit avant la fin de l'évènement (le plus d'heures, le moins de relances).

Avant l'ouverture (demande du joueur, 17/12/2026) : une Fouille qui se termine après l'ouverture compte pour l'évènement. Dans
les 24 h qui précèdent l'ouverture, les Fouilles partent donc en 24 h (elles finissent après l'ouverture et comptent dès le
début) ; la Fouille avec Mira prend la plus courte durée qui finit après l'ouverture (elle est libre plus tôt pour la suivante).
"""

from __future__ import annotations

from datetime import datetime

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
EMPTY_RECHECK_SECONDS = 6 * 3600  # sans évènement en mémoire, la page Missions est ouverte au plus toutes les 6 h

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
        row = out.setdefault(family, {"progress": 0.0, "goal": 0.0, "tiers": 0, "done": 0})
        row["progress"] = max(row["progress"], progress)
        row["goal"] = max(row["goal"], target)
        row["tiers"] += 1
        row["done"] += 1 if mission.get("completed") or progress >= target else 0
    return out


def active_event(cache: dict, now: float) -> dict | None:
    """L'évènement de Fouilles en cours, lu dans la mémoire du jeu. None : aucun en cours (ou mémoire vide)."""
    if not isinstance(cache, dict):
        return None
    for entry in cache.get("entries") or []:
        if not isinstance(entry, dict) or entry.get("archetype") != ARCHETYPE or not _is_running(entry, now):
            continue
        return {"id": entry.get("id"), "title": entry.get("title") or "", "starts_at": epoch_seconds(entry.get("starts_at")),
                "ends_at": epoch_seconds(entry.get("ends_at")), "fetched_at": epoch_seconds(cache.get("fetched_at")),
                "families": _families(entry.get("missions") or [])}
    return None


def upcoming_event(cache: dict, now: float) -> dict | None:
    """L'évènement de Fouilles annoncé qui n'a pas encore commencé (le plus proche). None : aucun."""
    if not isinstance(cache, dict):
        return None
    found = []
    for entry in cache.get("entries") or []:
        if not isinstance(entry, dict) or entry.get("archetype") != ARCHETYPE:
            continue
        starts, ends = epoch_seconds(entry.get("starts_at")), epoch_seconds(entry.get("ends_at"))
        if starts is not None and starts > now and (ends is None or ends > starts):
            found.append({"id": entry.get("id"), "title": entry.get("title") or "", "starts_at": starts, "ends_at": ends})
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


def refresh_due(cache: dict, event: dict | None, now: float, last_visit: float) -> bool:
    """Faut-il ouvrir la page Missions pour que le jeu relise ses évènements ? Oui si la progression de l'évènement en cours a
    plus de 20 min, ou, sans évènement en mémoire, si elle est vide ou ancienne et que la dernière visite date de plus de 6 h."""
    fetched = epoch_seconds(cache.get("fetched_at")) if isinstance(cache, dict) else None
    if event is not None:
        return fetched is None or now - fetched > STALE_SECONDS
    old = fetched is None or now - fetched > EMPTY_RECHECK_SECONDS
    return old and now - last_visit > EMPTY_RECHECK_SECONDS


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


def choose_duration(mira: bool, left: dict[str, int], now: float, ends_at: float, sleep: tuple[float, float] | None,
                    delay_seconds: float) -> tuple[int, str] | None:
    """(durée en heures, raison) pour une Fouille qui part maintenant. `sleep` : (début de la pause, réveil) du planning ou None.
    None : aucune durée ne finit avant la fin de l'évènement (la Fouille garde ses réglages habituels)."""
    fits = [d for d in DURATIONS if now + d * 3600 + END_MARGIN_SECONDS <= ends_at]
    if not fits:
        return None
    night = sleep is not None and now + fits[0] * 3600 + delay_seconds >= sleep[0]
    wake = sleep[1] if sleep is not None else now
    if mira and left.get(MIRA, 0) > 0:
        return (_nearest(fits, now, wake), "Mira, nuit") if night else (fits[0], "objectif Mira")
    needed = [d for d in fits if left.get(duration_family(d), 0) > 0]
    if needed and not night:
        return max(needed, key=lambda d: (left[duration_family(d)] * d, d)), "objectif de durée"
    if needed:
        useful = [d for d in needed if now + d * 3600 >= wake - NIGHT_IDLE_SECONDS]
        if useful:
            return _nearest(useful, now, wake), "objectif de durée, nuit"
        return _nearest(fits, now, wake), "nuit (objectifs courts gardés pour le jour)"
    return fits[-1], "objectifs faits : le plus d'heures"


def summary(event: dict, left: dict[str, int]) -> dict:
    """Ce que l'interface affiche : l'évènement, sa fin, et pour chaque objectif suivi « fait / objectif » et le reste."""
    rows = []
    for family in GOAL_FAMILIES:
        row = event["families"].get(family)
        if row:
            rows.append({"family": family, "progress": int(row["progress"]), "goal": int(row["goal"]), "left": left.get(family, 0)})
    return {"id": event["id"], "title": event["title"], "starts_at": event.get("starts_at"), "ends_at": event["ends_at"],
            "fetched_at": event["fetched_at"], "goals": rows}


def pre_summary(event: dict) -> dict:
    """Ce que le bot retient d'un évènement annoncé, pas encore ouvert (pas encore d'objectifs suivis)."""
    return {"id": event["id"], "title": event["title"], "starts_at": event["starts_at"], "ends_at": event["ends_at"],
            "fetched_at": None, "goals": []}

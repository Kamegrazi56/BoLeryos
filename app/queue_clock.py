"""Heure de fin de la file d'attente affichée par le jeu (Installations, Laboratoire, Chantier spatial, Population).

Relevé sur le vrai jeu (Kael et Asterion, 03/12) : tant qu'une construction ou une recherche tourne, la page montre
« Construction · Synthétiseur d'Éther · Niv. 17 · 1h 13m · (21:28:14) » puis « FILE D'ATTENTE (21:28:14) ». L'heure entre
parenthèses est la fin de toute la file, sur l'horloge du jeu (en haut à droite). On calcule l'écart entre les deux horloges :
il ne dépend donc pas du fuseau du conteneur. Pour une file de plus de 24 h, l'horloge seule ne dit pas le jour : la durée
restante (« 1j 13h », approximative) le départage.
"""

from __future__ import annotations

import re
import time

from .durations import parse_duration

DAY_SECONDS = 86400.0
_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")

# Horloge d'en-tête (feuille « HH:MM:SS » dans un bouton) ; fin de file = feuille « (HH:MM:SS) » du bloc « FILE D'ATTENTE » ;
# durée restante = feuille juste avant elle. Le texte est lu même si l'horloge est cachée par la largeur de la fenêtre.
READ_QUEUE_JS = r"""
() => {
  const text = (el) => (el.textContent || '').replace(/\s+/g, ' ').trim();
  const leavesOf = (root) => [...root.querySelectorAll('*')].filter((e) => e.children.length === 0 && text(e) !== '');
  // Kael affiche aussi le jour et le mois. La durée restante départage les files de plusieurs jours.
  const AT = /^\((?:\d{1,2}\/\d{1,2}\s+)?(\d{1,2}:\d{2}(?::\d{2})?)\)$/;
  const leaves = leavesOf(document);
  const clock = leaves.find((e) => /^\d{2}:\d{2}:\d{2}$/.test(text(e)) && e.closest('button'));
  const label = leaves.find((e) => /^FILE D.ATTENTE$/i.test(text(e)));
  const out = { now: clock ? text(clock) : null, end: null, left: null };
  if (!label) return out;
  // Relevé du vrai jeu : le bloc contient la ligne « Construction · nom · Niv. · durée · (heure) » puis la ligne
  // « FILE D'ATTENTE | (heure) » : on remonte jusqu'au bloc qui porte les deux heures, et on prend la première (celle de la
  // ligne de la construction, précédée de la durée restante).
  for (const wanted of [2, 1]) {
    let box = label;
    for (let depth = 0; box && depth < 8 && leavesOf(box).filter((e) => AT.test(text(e))).length < wanted; depth++) box = box.parentElement;
    if (!box || leavesOf(box).filter((e) => AT.test(text(e))).length < wanted) continue;
    const inside = leavesOf(box);
    const at = inside.findIndex((e) => AT.test(text(e)));
    if (at >= 4 && text(inside[at - 4]) === "Construction") {
      const match = /^Niv\.\s*(\d+)$/i.exec(text(inside[at - 2]));
      if (match) out.building = {name: text(inside[at - 3]), level: Number(match[1])};
    }
    out.end = AT.exec(text(inside[at]))[1];
    out.left = at > 0 ? text(inside[at - 1]) : null;
    return out;
  }
  return out;
}
"""


def clock_seconds(text: str | None) -> float | None:
    """« 21:28:14 » → 77294.0 ; « 21:28 » → 77280.0 ; None si illisible."""
    match = _CLOCK_RE.match((text or "").strip())
    if not match:
        return None
    hours, minutes, seconds = int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)
    if hours > 23 or minutes > 59 or seconds > 59:
        return None
    return hours * 3600.0 + minutes * 60.0 + seconds


def seconds_left(raw: dict | None) -> float | None:
    """Secondes avant la fin de la file d'après une lecture {now, end, left} ; None s'il n'y a pas de file ou si elle est illisible."""
    if not raw:
        return None
    now, end = clock_seconds(raw.get("now")), clock_seconds(raw.get("end"))
    if now is None or end is None:
        return None
    base = (end - now) % DAY_SECONDS
    approx = parse_duration(raw.get("left") or "")
    if approx is not None and approx > DAY_SECONDS / 2:  # file longue : l'horloge seule ne donne pas le jour
        base += max(0, round((approx - base) / DAY_SECONDS)) * DAY_SECONDS
    return base


def queue_end(raw: dict | None, now: float | None = None) -> float | None:
    """Heure de fin de la file (secondes depuis 1970), ou None."""
    left = seconds_left(raw)
    return None if left is None else (time.time() if now is None else now) + left


async def read_queue_end(page) -> float | None:
    """Fin de la file affichée par la page ouverte ; None si aucune file n'est affichée (ou si l'horloge est illisible)."""
    return queue_end(await page.evaluate(READ_QUEUE_JS))

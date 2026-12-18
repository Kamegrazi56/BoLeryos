"""Unités parties en exploration, par planète d'origine : lues dans « Missions en cours » (Opérations › Exploration), GRAZI-294.

Code public du jeu (relevé le 18/12/2026, `OperationsLauncher-*.js`) : chaque carte d'exploration en cours affiche « Vers <adresse> »
(la brèche visée), l'heure de fin, « N Unités » et une bulle cachée « Composition de la flotte » avec une ligne par unité (nom
affiché, puis quantité). La bulle est toujours dans la page (seulement rendue invisible) : son texte se lit sans survol.
La carte ne dit pas d'où part l'exploration : la planète est retrouvée par la brèche, que le bot relève chaque jour pour chaque
planète (Réglages › Exploration). Une brèche inconnue ou partagée par plusieurs planètes ne permet pas de conclure : ces unités
ne sont pas attribuées (le journal le dit).

Sert au minimum à garder des Appareils spé : une unité en exploration n'est plus en stock sur sa planète, mais elle reviendra.
Sans ce décompte, le bot en reconstruisait pendant le voyage et dépassait le minimum à leur retour.
"""

from __future__ import annotations

import asyncio
import time

from .numbers import norm
from .planets import GameUiError
from .recruiter import parse_count

PAGE_WAIT_SECONDS = 15.0
STABLE_SECONDS = 6.0
POLL_SECONDS = 0.4

# {active: [n, max] ou null, empty: bool, cards: [{dest, units: [[nom, quantité brute]]}]}
AWAY_JS = """() => {
  const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
  const ADDRESS = /Vers\\s+([A-Z]\\d{2} \\d{2} \\d{2})/;
  const leaves = [...document.querySelectorAll('main *')].filter((e) => e.children.length === 0 && text(e));
  const cards = [];
  const seen = new Set();
  for (const head of leaves) {
    if (text(head) !== 'Composition de la flotte') continue;
    let card = head.parentElement;
    while (card && card.tagName !== 'MAIN' && !ADDRESS.test(text(card))) card = card.parentElement;
    if (!card || card.tagName === 'MAIN' || seen.has(card)) continue;
    seen.add(card);
    const list = head.nextElementSibling;
    const units = list ? [...list.children].map((row) => [...row.children].map(text)).filter((r) => r.length === 2) : [];
    cards.push({ dest: ADDRESS.exec(text(card))[1], units });
  }
  const label = leaves.find((e) => text(e).toLowerCase().startsWith('explorations actives'));
  let box = label;
  while (box && !/\\d+\\s*\\/\\s*\\d+/.test(text(box))) box = box.parentElement;
  const m = box ? /(\\d+)\\s*\\/\\s*(\\d+)/.exec(text(box).slice(text(box).toLowerCase().indexOf('explorations actives'))) : null;
  const empty = leaves.some((e) => /^Aucune exploration en cours/i.test(text(e)));
  return { active: m ? [Number(m[1]), Number(m[2])] : null, empty, cards };
}"""


def planet_of(breaches: dict) -> dict[str, str | None]:
    """{adresse de brèche: planète}, ou None quand plusieurs planètes visent la même brèche (on ne sait pas laquelle)."""
    out: dict[str, str | None] = {}
    for planet, breach in (breaches or {}).items():
        address = str((breach or {}).get("address") or "").strip()
        if address:
            out[address] = None if address in out else planet
    return out


def parse_away(cards: list[dict], breaches: dict) -> tuple[dict[tuple[str, str], int], int]:
    """Cartes brutes de AWAY_JS → ({(planète, nom normalisé de l'unité): quantité partie}, cartes sans planète sûre).
    Une quantité illisible est ignorée (on ne devine pas)."""
    planets = planet_of(breaches)
    away: dict[tuple[str, str], int] = {}
    unknown = 0
    for card in cards or []:
        planet = planets.get(str(card.get("dest") or ""))
        if planet is None:
            unknown += 1
            continue
        for row in card.get("units") or []:
            count = parse_count(row[1]) if len(row) == 2 else None
            if count:
                key = (planet, norm(str(row[0])))
                away[key] = away.get(key, 0) + count
    return away, unknown


def consistent(raw: dict) -> bool:
    """Lecture complète : autant de cartes que d'explorations actives (ou « Aucune exploration en cours » et 0 active)."""
    active = raw.get("active")
    if not active:
        return False
    if active[0] == 0:
        return raw.get("empty", False) or not raw.get("cards")
    return len(raw.get("cards") or []) == active[0]


async def read_away(pass_, method: str, breaches: dict) -> tuple[dict[tuple[str, str], int], int]:
    """Ouvre Opérations › Exploration et lit les unités parties. Lève GameUiError si la liste ne se lit pas de façon sûre."""
    await pass_._goto(f"operations?method={method}&mission=EXPLORATION")
    end = time.monotonic() + PAGE_WAIT_SECONDS
    raw = await pass_.page.evaluate(AWAY_JS)
    while not consistent(raw) and time.monotonic() < end:
        await asyncio.sleep(POLL_SECONDS)
        raw = await pass_.page.evaluate(AWAY_JS)
    if not consistent(raw):
        raise GameUiError("explorations en cours illisibles (le nombre de cartes ne correspond pas au compteur)")
    stable_end = time.monotonic() + STABLE_SECONDS
    while time.monotonic() < stable_end:  # deux lectures identiques : la page peut encore se remplir
        await asyncio.sleep(POLL_SECONDS * 2)
        again = await pass_.page.evaluate(AWAY_JS)
        if again == raw:
            return parse_away(raw["cards"], breaches)
        raw = again
    raise GameUiError("explorations en cours instables à la lecture")


def describe_away(away: dict[tuple[str, str], int], labels: dict[str, str]) -> str:
    """« 40 Grand Transporteur (Colonie 2) » pour le journal ; seules les unités suivies (`labels` : nom normalisé → nom)."""
    return ", ".join(f"{n} {labels[name]} ({planet})" for (planet, name), n in sorted(away.items()) if name in labels)

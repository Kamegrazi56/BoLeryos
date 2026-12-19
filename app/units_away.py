"""Appareils partis en exploration, lus dans le radar « Missions en cours » (GRAZI-294)."""

from __future__ import annotations

import asyncio
import time

from playwright.async_api import ElementHandle, Error as PlaywrightError

from .numbers import norm
from .planets import GameUiError
from .recruiter import parse_count

PAGE_WAIT_SECONDS = 15.0
POLL_SECONDS = 0.4

# Le formulaire indique le total. Les cartes du radar indiquent l'origine réelle et le détail du manifeste.
EXPLORATION = "main .fleet-radar-mission:has(.fleet-radar-mission__name:text-is('Exploration'))"
RADAR_STATE_JS = r"""() => {
  const count = document.querySelector('[data-testid="exploration-sidebar-metrics"]');
  const active = /Explorations actives\s*(\d+)\s*\/\s*\d+/i.exec(count?.textContent ?? '');
  const cards = [...document.querySelectorAll('main .fleet-radar-mission')].filter(
    (card) => card.querySelector('.fleet-radar-mission__name')?.textContent.trim() === 'Exploration'
  );
  return { active: active ? Number(active[1]) : null, cards: cards.length };
}"""

MANIFEST_JS = """(mission) => {
  const card = mission.closest('.fleet-movement-card');
  const origin = card?.querySelector('[data-testid="fleet-radar-left-endpoint"]');
  const label = origin?.querySelector('.fleet-radar-endpoint__label')?.textContent.trim();
  const planet = origin?.querySelector('.fleet-radar-endpoint__planet')?.textContent.trim();
  const detail = mission.querySelector('.fleet-radar-detail');
  if (!detail || label !== 'Origine') return null;
  const rows = [...(detail.children[1]?.children ?? [])];
  const start = rows.findIndex((row) => row.firstElementChild?.textContent.trim() === 'Appareils spécialisés');
  if (start < 0) return { planet, total: '0', units: [] };
  const units = [];
  for (const row of rows.slice(start + 1)) {
    const name = row.firstElementChild;
    if (!name?.hasAttribute('title')) break;
    units.push([name.textContent.trim(), row.lastElementChild.textContent.trim()]);
  }
  return { planet, total: rows[start].lastElementChild.textContent.trim(), units };
}"""


async def _manifest(mission: ElementHandle) -> tuple[str, list[tuple[str, int]]]:
    try:
        toggle = await mission.query_selector("button.fleet-radar-manifest__toggle")
        if toggle is None:
            raise GameUiError("explorations en cours illisibles (bouton du manifeste absent)")
        opened = await toggle.get_attribute("aria-expanded") != "true"
        if opened:
            await toggle.click(timeout=2500)
        data = await mission.evaluate(MANIFEST_JS)
        if opened:
            await toggle.click(timeout=2500)
    except PlaywrightError as exc:
        raise GameUiError("explorations en cours illisibles (le manifeste ne s’ouvre pas)") from exc
    if not data or not data["planet"]:
        raise GameUiError("explorations en cours illisibles (planète de départ ou manifeste indisponible)")
    units = [(norm(name), parse_count(raw)) for name, raw in data["units"]]
    total = parse_count(data["total"])
    if total is None or any(not name or not count for name, count in units) or sum(count or 0 for _, count in units) != total:
        raise GameUiError("explorations en cours illisibles (composition incomplète)")
    return data["planet"], [(name, count) for name, count in units if count]


async def read_away(pass_, method: str, planets: set[str]) -> tuple[dict[tuple[str, str], int], int]:
    """Ouvre Opérations › Exploration et lit les manifestes des missions affichées."""
    await pass_._goto(f"operations?method={method}&mission=EXPLORATION")
    end = time.monotonic() + PAGE_WAIT_SECONDS
    previous = None
    while True:
        state = await pass_.page.evaluate(RADAR_STATE_JS)
        if state == previous and state["active"] == state["cards"]:
            break
        if time.monotonic() >= end:
            raise GameUiError(f"explorations en cours illisibles (compteur : {state['active']}, cartes lues : {state['cards']})")
        previous = state
        await asyncio.sleep(POLL_SECONDS)
    away: dict[tuple[str, str], int] = {}
    unknown = 0
    missions = await pass_.page.locator(EXPLORATION).element_handles()
    for mission in missions:
        await pass_._guard()
        planet, units = await _manifest(mission)
        if planet not in planets:
            unknown += 1
            continue
        for name, count in units:
            away[(planet, name)] = away.get((planet, name), 0) + count
    if len(missions) != state["cards"] or state != await pass_.page.evaluate(RADAR_STATE_JS):
        raise GameUiError("explorations en cours instables à la lecture")
    return away, unknown


def describe_away(away: dict[tuple[str, str], int], labels: dict[str, str]) -> str:
    """Liste les appareils suivis, avec leur planète de départ."""
    return ", ".join(f"{n} {labels[name]} ({planet})" for (planet, name), n in sorted(away.items()) if name in labels)

"""Exploration par les Piliers : composition automatique jusqu'au « Plafond de gains par exploration » (GRAZI-224).

Relevé sur le vrai jeu (Kael, 10/12/2026, Opérations › Piliers › Exploration, rien n'a été lancé) :
  - la page affiche « Plafond de gains par exploration » (ex. « 919 262 équiv. Fer ») et un panneau « Gain potentiel » avec
    « Poids de l'exploration », « Gain ressources potentiel » et « Fret disponible » ;
  - chaque unité a un poids et un fret propres (Soldat 7 et 0 ; Petit Transporteur 4 500 et 24 600 ; Grand Transporteur
    13 000 et 123 000) ; le poids et le fret affichés sont les sommes exactes des unités saisies ;
  - gain potentiel = min(2 × poids, plafond) ; les textes du jeu disent que le butin dépend du poids engagé, du plafond ET du
    fret (« une soute pleine peut empêcher un gain », « envoyer davantage ne dépasse pas le plafond »).
Le bot ne devine donc rien : il saisit UNE unité à la fois pour lire son poids et son fret sur la page, calcule les quantités
(poids ≥ plafond / rapport, fret ≥ plafond) avec les seules unités autorisées par le joueur, les saisit, puis RELIT le panneau.
Si le plafond n'est pas atteignable ou si la relecture ne le confirme pas, la planète est sautée : rien n'est lancé.
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass

from . import human
from .planets import GameUiError

READ_WAIT_SECONDS = 2.0  # attente de la mise à jour du panneau après une saisie
READ_STEP_SECONDS = 0.25

# Lit le plafond, les trois lignes du panneau « Gain potentiel » et, par unité, le stock (« Disponibles : N »).
# Un nombre qui n'est pas fait que de chiffres (« 3,5 M ») est refusé (null) plutôt que mal lu.
PANEL_JS = """() => {
  const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
  const shown = (el) => el.getClientRects().length > 0;
  const whole = (t) => (/^[\\d\\s\\u00a0\\u202f]+$/.test(t) ? Number(t.replace(/\\D/g, '')) : null);
  const leaves = [...document.querySelectorAll('main *')].filter((e) => e.children.length === 0 && shown(e) && text(e));
  const after = (label) => {
    const i = leaves.findIndex((e) => text(e) === label);
    return i >= 0 && leaves[i + 1] ? text(leaves[i + 1]) : null;
  };
  const capText = after('Plafond de gains par exploration');
  const cap = capText && /^([\\d\\s\\u00a0\\u202f]+)\\s*équiv/.test(capText) ? whole(/^([\\d\\s\\u00a0\\u202f]+)\\s*équiv/.exec(capText)[1].trim()) : null;
  const rows = {};
  for (const input of document.querySelectorAll('main input[aria-label^="Quantité "]')) {
    if (!shown(input)) continue;
    let box = input.parentElement;
    while (box && !/Disponibles\\s*:/.test(text(box))) box = box.parentElement;
    const m = box ? /Disponibles\\s*:\\s*([\\d\\s\\u00a0\\u202f]+)/.exec(text(box)) : null;
    rows[input.getAttribute('aria-label').slice('Quantité '.length)] = m ? whole(m[1].trim()) : null;
  }
  const num = (label) => { const t = after(label); return t === null ? null : whole(t); };
  return { cap, weight: num("Poids de l'exploration"), gain: num('Gain ressources potentiel'), cargo: num('Fret disponible'), rows };
}"""


@dataclass(frozen=True)
class Unit:
    """Une unité autorisée : stock utilisable par exploration, poids et fret d'UNE unité (lus sur la page)."""

    name: str
    available: int
    weight: int
    cargo: int


def _n(value: int) -> str:
    """Nombre lisible : « 919 262 »."""
    return f"{value:,}".replace(",", " ")


def _take(unit: Unit, need: int, per_unit: int, plan: dict[str, int]) -> int:
    """Ajoute à `plan` les unités nécessaires (au plus le stock) pour couvrir `need` ; renvoie ce qui a été couvert."""
    if need <= 0 or per_unit <= 0:
        return 0
    count = min(unit.available - plan.get(unit.name, 0), math.ceil(need / per_unit))
    if count <= 0:
        return 0
    plan[unit.name] = plan.get(unit.name, 0) + count
    return count * per_unit


def _cover_cargo(carriers: list[Unit], need: int, plan: dict[str, int]) -> None:
    """Fret : les transporteurs les plus efficaces d'abord (fret par poids), puis le plus petit qui finit le travail."""
    for unit in sorted(carriers, key=lambda u: -u.cargo / max(u.weight, 1)):
        count = min(unit.available, need // unit.cargo)
        if count:
            plan[unit.name] = count
            need -= count * unit.cargo
    if need <= 0:
        return
    left = [u for u in carriers if plan.get(u.name, 0) < u.available]
    fitting = [u for u in left if u.cargo >= need]
    unit = min(fitting, key=lambda u: u.cargo) if fitting else max(left, key=lambda u: u.cargo, default=None)
    while unit is not None and need > 0 and plan.get(unit.name, 0) < unit.available:
        plan[unit.name] = plan.get(unit.name, 0) + 1
        need -= unit.cargo


def plan_quantities(cap: int, ratio: float, units: list[Unit]) -> tuple[dict[str, int], str]:
    """(quantités par unité, raison d'échec). Vise un poids ≥ plafond / rapport ET un fret ≥ plafond, avec le moins d'unités
    possible : transporteurs d'abord pour le fret, puis les autres unités (dans l'ordre du joueur) pour le poids restant,
    puis, si ça ne suffit pas, les transporteurs encore disponibles. Échec : le plafond n'est pas atteignable."""
    if cap <= 0 or ratio <= 0:
        return {}, "plafond ou rapport poids/gain illisible"
    usable = [u for u in units if u.available > 0 and u.weight > 0]
    plan: dict[str, int] = {}
    by_name = {u.name: u for u in usable}
    _cover_cargo([u for u in usable if u.cargo > 0], cap, plan)
    weight = sum(count * by_name[n].weight for n, count in plan.items())
    need = math.ceil(cap / ratio)
    for unit in [u for u in usable if u.cargo == 0] + sorted((u for u in usable if u.cargo > 0), key=lambda u: -u.weight):
        weight += _take(unit, need - weight, unit.weight, plan)
    fret = sum(count * by_name[n].cargo for n, count in plan.items())
    if weight < need or fret < cap:
        return {}, (f"plafond non atteignable avec les unités autorisées : poids {_n(weight)} sur {_n(need)} nécessaires "
                    f"et fret {_n(fret)} sur {_n(cap)}")
    return plan, ""


# ------------------------------------------------------------------------------ pages
async def read_panel(ep) -> dict:
    """Plafond, poids, gain, fret et stocks de la page ouverte ; GameUiError si un nombre n'est pas lisible."""
    panel = await ep._eval(PANEL_JS)
    missing = [k for k in ("cap", "weight", "gain", "cargo") if panel.get(k) is None]
    if missing:
        raise GameUiError("panneau « Gain potentiel » illisible (" + ", ".join(missing) + ")")
    return panel


async def _set_quantity(ep, name: str, quantity: int) -> None:
    field = ep.page.get_by_label(f"Quantité {name}", exact=True)
    if not await field.count():
        raise GameUiError(f"unité « {name} » absente de la page")
    await ep._guard()
    await human.click(ep.page, field.first, ep.settings)
    await field.first.fill(str(quantity))


async def _panel_after(ep, previous: dict) -> dict:
    """Panneau relu une fois mis à jour (poids ou fret différent de `previous`) ; à défaut, après le délai, tel quel."""
    end = time.monotonic() + READ_WAIT_SECONDS
    while True:
        panel = await read_panel(ep)
        if (panel["weight"], panel["cargo"]) != (previous["weight"], previous["cargo"]) or time.monotonic() >= end:
            return panel
        await asyncio.sleep(READ_STEP_SECONDS)


async def measure(ep, names: list[str], copies: int) -> tuple[list[Unit], float, dict]:
    """Une unité à la fois : « 1 » saisi, poids et fret lus, puis « 0 ». Renvoie les unités, le rapport gain/poids et le panneau de départ."""
    for name in names:
        await _set_quantity(ep, name, 0)
    base = await read_panel(ep)
    if base["weight"] != 0:
        raise GameUiError("des unités non autorisées sont déjà sélectionnées sur la page")
    units: list[Unit] = []
    ratio = 0.0
    for name in names:
        stock = base["rows"].get(name)
        if not stock:
            continue
        await _set_quantity(ep, name, 1)
        one = await _panel_after(ep, base)
        await _set_quantity(ep, name, 0)
        if one["weight"] > 0:
            ratio = ratio or one["gain"] / one["weight"]
            units.append(Unit(name, stock // copies, one["weight"], one["cargo"]))
        await _panel_after(ep, one)
    return units, ratio, base


async def auto_fill(ep, names: list[str], copies: int) -> str:
    """Règle les quantités des unités autorisées pour atteindre le plafond. Renvoie "" si c'est fait et confirmé, sinon la raison
    pour laquelle la planète doit être sautée (aucune unité n'est alors lancée)."""
    units, ratio, base = await measure(ep, names, copies)
    if not units:
        return "aucune unité autorisée n'est disponible sur cette planète"
    plan, why = plan_quantities(base["cap"], ratio, units)
    if why:
        return why
    for name, quantity in plan.items():
        await _set_quantity(ep, name, quantity)
    final = await _panel_after(ep, base)
    if final["gain"] < final["cap"] or final["cargo"] < final["cap"]:
        return (f"contrôle après saisie : gain potentiel {final['gain']} et fret {final['cargo']} pour un plafond de "
                f"{final['cap']}, rien n'est lancé")
    return ""

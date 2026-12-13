"""Sécurité des hangars : jamais de transport ni de construction si un hangar ne peut pas contenir le coût (GRAZI-262).

Le jeu affiche la capacité de chaque ressource de chaque planète dans la liste des planètes (panneau « Planètes » des
utilitaires) : à côté de « FER : 3 598 » vient un élément `role="meter"` au libellé « 16 281 600 cap. ». Si cette capacité est
sous le coût d'une ressource de la construction, la planète ne pourra jamais l'avoir en stock : les ressources envoyées par
transport déborderaient (perdues) et la construction ne partirait pas. Le bot n'envoie alors rien et ne lance rien, et il dit
quel hangar améliorer.

Lecture : un relevé de structure de Kael (13/12/2026) montre ces éléments dans le DOM même panneau fermé (ils ne sont pas
visibles). Si le relevé échoue (page différente, libellés changés), la sécurité ne bloque rien et le dit : on ne devine pas.
"""

from __future__ import annotations

from .numbers import norm, parse_amount

RESOURCES = ("Fer", "Cristal", "Éther")
HANGAR_OF = {"Fer": "Hangar de Fer", "Cristal": "Hangar de Cristal", "Éther": "Cuve d'Éther"}

# Parcourt les libellés du panneau des planètes dans l'ordre du document, sans dépendre de l'imbrication : un bouton
# « <nom> <coordonnées> » ouvre une planète, « FER : n » annonce une ressource, le « meter » qui suit donne sa capacité.
# Renvoie {nom normalisé de la planète : {"Fer": "16 281 600 cap.", …}}.
READ_CAPACITIES_JS = r"""
() => {
  const norm = (s) => s.replace(/[’‘]/g, "'").toLowerCase().replace(/\s+/g, ' ').trim();
  const root = document.querySelector('[data-testid="planet-utility-scroll"]');
  const out = {};
  if (!root) return out;
  const COORD = /^(.*\S)\s+[A-Z]\d{2} \d{2} \d{2}$/;
  const STOCK = /^(FER|CRISTAL|ÉTHER)\s*:/i;
  let planet = null, pending = null;
  for (const el of root.querySelectorAll('[aria-label]')) {
    const label = el.getAttribute('aria-label') || '';
    const named = COORD.exec(label);
    if (el.tagName === 'BUTTON' && named) { planet = norm(named[1]); pending = null; out[planet] = out[planet] || {}; continue; }
    const stock = STOCK.exec(label);
    if (stock) { pending = stock[1][0].toUpperCase() + stock[1].slice(1).toLowerCase(); continue; }
    if (planet && pending && el.getAttribute('role') === 'meter') { out[planet][pending] = label; pending = null; }
  }
  return out;
}
"""


def parse_capacity(raw: str | None) -> float | None:
    """« 16 281 600 cap. » → 16281600.0 ; texte absent ou illisible → None (jamais de valeur devinée)."""
    if not raw:
        return None
    text = str(raw).strip()
    if text.lower().endswith("cap."):
        text = text[:-4].strip()
    try:
        return parse_amount(text)
    except ValueError:
        return None


def capacities_of(read: dict[str, dict[str, str]] | None, planet: str) -> dict[str, float] | None:
    """Capacités {ressource : nombre} de `planet` d'après le relevé de la page ; None si la planète ou ses capacités sont absentes."""
    row = (read or {}).get(norm(planet))
    if not row:
        return None
    caps = {k: v for k, v in ((k, parse_capacity(raw)) for k, raw in row.items()) if v is not None}
    return caps or None


def too_small(costs: dict[str, float | None], caps: dict[str, float]) -> dict[str, tuple[float, float]]:
    """Ressources dont la capacité du hangar est SOUS le coût : {ressource : (coût, capacité)}. Capacité ou coût inconnus : ignorés."""
    out: dict[str, tuple[float, float]] = {}
    for name in RESOURCES:
        cost, cap = costs.get(name), caps.get(name)
        if cost and cap is not None and cap < cost:
            out[name] = (cost, cap)
    return out


def _spaced(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ")


def describe(blocked: dict[str, tuple[float, float]]) -> str:
    """Phrase pour le journal : chaque ressource, sa capacité, le coût, et le hangar à améliorer."""
    return " ; ".join(f"{name} : capacité {_spaced(cap)} pour un coût de {_spaced(cost)} ({HANGAR_OF[name]} à améliorer)"
                      for name, (cost, cap) in blocked.items())

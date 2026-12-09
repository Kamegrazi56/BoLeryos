"""Lectures communes à la Galaxie et aux rapports de drone : liste des Errants visibles, refus « piliers désactivés », montants.

La campagne d'espionnage manuelle (onglet Espionnage des Réglages) a été supprimée : le sondage des Errants (onglet Errants)
et le scan quotidien la remplacent. Ne restent ici que les morceaux que ces fonctions réutilisent.

Relevé sur le vrai jeu (2026-11-07) :
  - Galaxie : liste « Fenêtre visible / Vue d'ensemble » (lignes `.continuous-inspector__list-row`, 25 par page) ; un Errant
    porte « [AI] » ; boutons aria-label Flotte / Piliers / Sonde / Drone (Drone grisé : cible hors du ratio ×2).
  - Clic sur Drone : soit un message de quelques secondes « Impossible d'atteindre la cible : les piliers de la colonie de
    destination sont désactivés. », soit la fenêtre « Rapport de drone : <planète> » (Fer / Cristal / Éther).
"""

from __future__ import annotations

import re

from .numbers import parse_amount

CLOSED_RE = re.compile(r"piliers.*désactivés", re.I)

_PRELUDE_JS = """
const text = (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim();
const ADDRESS = /[A-Z]\\d{2} \\d{2} \\d{2}/;
const rows = () => [...document.querySelectorAll('.continuous-inspector__list-row')];
const errant = (row) => /\\[AI\\]/.test(text(row)) && ADDRESS.test(text(row));
const drone = (row) => row.querySelector('button[aria-label="Drone"]');
"""

TARGETS_JS = (
    "() => {"
    + _PRELUDE_JS
    + """
  const out = [];
  for (const row of rows().filter(errant)) {
    const address = ADDRESS.exec(text(row))[0];
    if (out.some((t) => t.address === address)) continue;
    const label = [...row.querySelectorAll('button')].map(text).find((t) => t.includes(address)) || '';
    const name = label.replace(address, '').replace(/[·\\s]+$/, '').trim();
    const button = drone(row);
    // faction : début du nom de l'image d'avatar (vu sur le vrai jeu, 2026-11-11 : « thumbs/noctes-01-executeur-48.webp »)
    const avatar = row.querySelector('img');
    const file = avatar ? (avatar.getAttribute('src') || '').split('?')[0].split('/').pop().toLowerCase() : '';
    const faction = (/^(noctes|veyrs|haldens)-/.exec(file) || [])[1] || '';
    out.push({ address, name, faction, drone: !!button && !button.disabled && button.getAttribute('aria-disabled') !== 'true' });
  }
  return out;
}"""
)


def read_amount(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return parse_amount(raw)
    except ValueError:
        return None

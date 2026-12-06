"""Clics communs à l'espionnage manuel des Errants et au sondage des Errants classés : bouton Drone ou Sonde d'une ligne de la
Galaxie, réponse du jeu (message « Impossible … » ou fenêtre de rapport) et fermeture du rapport.

Relevé sur le vrai jeu (2026-11-07 pour le Drone, 2026-12-06 pour la Sonde) : le Drone ouvre tout de suite la fenêtre
`[role=dialog][aria-label="Espionnage"]` ; la Sonde ne montre rien (la flotte part, le rapport arrive dans la Messagerie).
"""

from __future__ import annotations

import asyncio
import time

from . import human
from .planets import GameUiError
from .step_clock import StepClock, lap

OUTCOME_SECONDS = 8.0  # attente du rapport ou du message après le clic sur Drone
DIALOG_GONE_SECONDS = 3.0
MESSAGE_GONE_SECONDS = 8.0  # un message du jeu reste environ 3 s

_MESSAGES_JS = """const messages = () => [...document.querySelectorAll('body *')]
  .filter((e) => !e.children.length && /^Impossible d/i.test((e.textContent || '').trim()))
  .map((e) => e.textContent.replace(/\\s+/g, ' ').trim());"""

# Messages « Impossible … » à l'écran avant le clic (un message encore affiché, même redessiné, n'est pas une réponse).
COUNT_MESSAGES_JS = "() => {" + _MESSAGES_JS + " return messages().length; }"

# Réponse au clic : rapport ouvert, ou un message « Impossible … » de plus qu'avant le clic.
OUTCOME_JS = (
    "(before) => {"
    + _MESSAGES_JS
    + """
  const dialog = document.querySelector('[role=dialog][aria-label="Espionnage"]');
  if (dialog && dialog.getClientRects().length) return { kind: 'report' };
  const now = messages();
  return now.length > before ? { kind: 'refused', text: now[now.length - 1] } : null;
}"""
)

REPORT_JS = """(names) => {
  const dialog = document.querySelector('[role=dialog][aria-label="Espionnage"]');
  if (!dialog) return null;
  const text = (e) => (e ? (e.textContent || '').replace(/\\s+/g, ' ').trim() : '');
  const leaves = [...dialog.querySelectorAll('*')].filter((e) => !e.children.length).map(text).filter(Boolean);
  const out = { title: leaves.find((t) => /^Rapport/i.test(t)) || '' };
  // Vrai jeu (Asterion, 2026-12-06) : `dl.message-report-resources`, une ligne par ressource dans l'ordre Fer, Cristal, Éther ; l'étiquette
  // n'est qu'une icône. Si le jeu écrit un jour le nom, on le préfère à l'ordre.
  const lines = [...dialog.querySelectorAll('dl.message-report-resources > div')].map((d) => ({ label: text(d.querySelector('dt')), value: text(d.querySelector('dd')) }));
  if (lines.length === names.length) {
    const named = names.every((n) => lines.some((l) => l.label === n));
    names.forEach((n, i) => { out[n] = (named ? lines.find((l) => l.label === n) : lines[i]).value || null; });
    return out;
  }
  for (const name of names) {
    const at = leaves.indexOf(name);
    out[name] = at >= 0 ? (leaves.slice(at + 1).find((t) => /\\d/.test(t)) || null) : null;
  }
  return out;
}"""

DIALOG_OPEN_JS = "() => { const d = document.querySelector('[role=dialog][aria-label=\"Espionnage\"]'); return !!d && d.getClientRects().length > 0; }"


class SpyClicks:
    """Méthodes partagées : suppose `self.page`, `self.settings` et `self._guard()` (voir `builder.ConstructionPass`)."""

    fast_clicks = False  # vrai pour le sondage des Errants (GRAZI-176) ; l'espionnage manuel garde ses clics lents

    async def _messages_gone(self) -> int:
        """Attend que le message « Impossible … » précédent disparaisse : tant qu'il est affiché, le jeu n'en ajoute pas
        un identique (vu sur le vrai jeu : deux refus de suite, un seul message). Renvoie le nombre restant."""
        end = time.monotonic() + MESSAGE_GONE_SECONDS
        while True:
            count = await self.page.evaluate(COUNT_MESSAGES_JS)
            if not count or time.monotonic() >= end:
                return count
            await asyncio.sleep(0.25)

    async def _outcome(self, before: int) -> dict | None:
        end = time.monotonic() + OUTCOME_SECONDS
        while time.monotonic() < end:
            found = await self.page.evaluate(OUTCOME_JS, before)
            if found:
                return found
            await asyncio.sleep(0.2)
        return None

    async def _close_report(self, button_label: str, clock: StepClock | None = None) -> None:
        page = self.page
        button = page.locator(f'[role=dialog][aria-label="Espionnage"] button[aria-label="{button_label}"]')
        if not await button.count():
            raise GameUiError(f"bouton « {button_label} » du rapport introuvable")
        await self._guard()
        lap(clock, "bouton fermer cherché")
        await human.click(page, button.first, self.settings, clock, fast=self.fast_clicks)
        end = time.monotonic() + DIALOG_GONE_SECONDS
        while time.monotonic() < end:
            if not await page.evaluate(DIALOG_OPEN_JS):
                lap(clock, "fermeture du rapport")
                return
            await asyncio.sleep(0.2)
        raise GameUiError("le rapport d'espionnage ne se ferme pas")

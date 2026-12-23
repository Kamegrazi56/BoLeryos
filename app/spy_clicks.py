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
CLICK_ACK_SECONDS = 4.0  # GRAZI-203 : un clic accepté montre le bandeau vert en moins de 1,5 s (relevé Kael) ; sans rien au bout de 4 s, il a été ignoré
CLICK_RETRIES = 2  # reprises du clic ignoré, avant de compter une erreur
CLICK_RETRY_PAUSE = 3.0  # le jeu ignore le clic tant que la carte se recharge après la recherche : on lui laisse le temps
DIALOG_GONE_SECONDS = 3.0
MESSAGE_GONE_SECONDS = 8.0  # un message du jeu reste environ 3 s

_MESSAGES_JS = """const messages = () => [...document.querySelectorAll('body *')]
  .filter((e) => !e.children.length && (/^Impossible d/i.test((e.textContent || '').trim()) ||
    (/carburant\\s+insuffisant/i.test(e.textContent) && e.getClientRects().length)))
  .map((e) => e.textContent.replace(/\\s+/g, ' ').trim());"""

# Un refus déjà affiché avant le clic ne concerne pas la nouvelle cible.
COUNT_MESSAGES_JS = "() => {" + _MESSAGES_JS + " return messages().length; }"
FUEL_WARNING_JS = "() => {" + _MESSAGES_JS + " return messages().find(t => /carburant insuffisant/i.test(t)) || ''; }"

# Le manque de carburant est prioritaire si plusieurs alertes s'affichent ensemble.
OUTCOME_JS = (
    "(before) => {"
    + _MESSAGES_JS
    + """
  const now = messages();
  const fuel = now.find(t => /carburant insuffisant/i.test(t));
  if (fuel) return { kind: 'refused', text: fuel };
  const dialog = document.querySelector('[role=dialog][aria-label="Espionnage"]');
  if (dialog && dialog.getClientRects().length) return { kind: 'report' };
  return now.length > before ? { kind: 'refused', text: now[now.length - 1] } : null;
}"""
)

# Bandeau vert du jeu quand une mission part : « Vortex généré. Mission d'espionnage en cours. » (relevé Kael 2026-12-07, GRAZI-203).
_ACCEPTED_JS = """const accepted = () => [...document.querySelectorAll('body *')]
  .filter((e) => !e.children.length && /^Vortex g[ée]n[ée]r[ée]/i.test((e.textContent || '').trim())).length;"""

# Bandeaux « Vortex généré » à l'écran avant le clic (même idée que pour les messages « Impossible »).
COUNT_ACCEPTED_JS = "() => {" + _ACCEPTED_JS + " return accepted(); }"

# Ce que le jeu a montré depuis le clic, avec [messages « Impossible » avant, bandeaux « Vortex généré » avant] :
# « report » (fenêtre ouverte), « refused » (message de refus de plus), « accepted » (bandeau vert de plus, le rapport suit) ou rien.
WATCH_JS = (
    "([before, acceptedBefore]) => {"
    + _MESSAGES_JS
    + _ACCEPTED_JS
    + """
  const dialog = document.querySelector('[role=dialog][aria-label="Espionnage"]');
  if (dialog && dialog.getClientRects().length) return { kind: 'report' };
  const now = messages();
  if (now.length > before) return { kind: 'refused', text: now[now.length - 1] };
  return accepted() > acceptedBefore ? { kind: 'accepted' } : null;
}"""
)

REPORT_JS = """(names) => {
  const dialog = document.querySelector('[role=dialog][aria-label="Espionnage"]');
  if (!dialog) return null;
  const text = (e) => (e ? (e.textContent || '').replace(/\\s+/g, ' ').trim() : '');
  const leaves = [...dialog.querySelectorAll('*')].filter((e) => !e.children.length).map(text).filter(Boolean);
  const out = { title: leaves.find((t) => /^Rapport/i.test(t)) || '' };
  // Vrai jeu (Kael, 2026-12-07) : un Errant mieux protégé donne « Accès : 0/6 » et « Données cryptées » partout, sans aucune ressource.
  out.noAccess = [...dialog.querySelectorAll('*')].some((e) => text(e).length < 60 && /Acc[èe]s\\s*:\\s*0\\s*\\/\\s*\\d+/i.test(text(e)));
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

# GRAZI-211 : quand un clic sur Drone reste sans réponse reconnue, on relève ce que le jeu a affiché d'autre (un message qu'on ne sait pas
# lire n'est pas un silence) et l'état du bouton cliqué. Textes visibles de l'écran, pris avant le clic puis comparés après.
LEAVES_JS = """() => [...new Set([...document.querySelectorAll('body *')]
  .filter((e) => !e.children.length && e.getClientRects().length)
  .map((e) => (e.textContent || '').replace(/\\s+/g, ' ').trim())
  .filter((t) => t && t.length <= 140))].slice(0, 2000)"""

# Arguments : [adresse, libellé du bouton, textes d'avant le clic]. Renvoie les textes apparus (messages d'abord), l'état du bouton
# (« ok », « grisé », « absent ») et, s'il est recouvert par un autre élément, la description de celui-ci.
SILENCE_JS = r"""([address, label, before]) => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const known = new Set(before || []);
  const fresh = [...new Set([...document.querySelectorAll('body *')]
    .filter((e) => !e.children.length && e.getClientRects().length).map(text))]
    .filter((t) => t && t.length <= 140 && !known.has(t) && /[A-Za-zÀ-ÿ]{3}/.test(t) && !/^\d{1,2}:\d{2}/.test(t));
  const message = /drone|impossible|trame|\brt\b|insuffisan|limite|trop|maximum|disponible|erreur|échec|réessay|patient|attend|quota|recharge/i;
  const news = [...fresh.filter((t) => message.test(t)), ...fresh.filter((t) => !message.test(t))].slice(0, 5);
  let button = 'absent', covered = '';
  for (const row of document.querySelectorAll('.continuous-inspector__list-row')) {
    if (!row.getClientRects().length || !text(row).includes('· ' + address)) continue;
    const b = row.querySelector('button[aria-label="' + label + '"]');
    if (!b) break;
    button = b.disabled || b.getAttribute('aria-disabled') === 'true' ? 'grisé' : 'ok';
    const r = b.getBoundingClientRect();
    const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    if (top && !b.contains(top) && !top.contains(b)) covered = (top.getAttribute('aria-label') || text(top) || top.tagName).slice(0, 60);
    break;
  }
  return { news, button, covered };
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

    async def _silence_note(self, address: str, label: str, leaves_before: list[str] | None) -> str:
        """Phrase de journal sur ce qui s'est passé à l'écran alors que le jeu n'a rien répondu de reconnu (vide si rien à dire).
        Ne gêne jamais le sondage : une lecture ratée donne une phrase vide."""
        try:
            facts = await self.page.evaluate(SILENCE_JS, [address, label, leaves_before or []])
        except Exception:  # noqa: BLE001 - page en navigation ou fausse page des tests : le diagnostic est facultatif
            return ""
        parts = []
        if facts["news"]:
            parts.append("le jeu a affiché : " + " ; ".join(f"« {t} »" for t in facts["news"]))
        if facts["button"] != "ok":
            parts.append(f"bouton {label} {facts['button']}")
        if facts["covered"]:
            parts.append(f"bouton recouvert par « {facts['covered']} »")
        return (" (" + " ; ".join(parts) + ")") if parts else " (rien de nouveau à l'écran, bouton libre)"

    async def _watch(self, before: int, accepted_before: int, seconds: float) -> dict | None:
        """Attend jusqu'à `seconds` que le jeu montre quelque chose après le clic (voir WATCH_JS) ; None si rien n'apparaît."""
        end = time.monotonic() + seconds
        while True:
            found = await self.page.evaluate(WATCH_JS, [before, accepted_before])
            if found or time.monotonic() >= end:
                return found or None
            await asyncio.sleep(0.2)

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

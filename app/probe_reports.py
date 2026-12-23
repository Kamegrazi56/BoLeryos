"""Messagerie du jeu : lecture des rapports de sonde (le Drone, lui, ouvre une fenêtre tout de suite).

Relevé sur le vrai jeu (Asterion, 2026-12-06) : le bouton « Messagerie » de l'en-tête ouvre « Communication » ; l'onglet « Espionnage »
liste les rapports (`.message-inbox-row` : nom du joueur, `.message-inbox-target` = planète, `.message-inbox-coordinates` = adresse,
`time` = « 06/12 09:54 ») ; le lecteur affiche `h1.message-reader-subject` (« Rapport de sonde : <planète> »), la date complète
(`.message-reader-date time` : « 06/12/2026 09:54 »), l'identifiant du rapport (`.message-reader-identifiers`) et les ressources
(`dl.message-report-resources`, une ligne par Fer, Cristal, Éther). Rien n'est supprimé : les rapports restent dans la Messagerie.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .planning import TIMEZONE
from .spying import RESOURCES

MAIL_BUTTON = "Messagerie"
MAIL_TAB = "Espionnage"
CLOCK_MARGIN = timedelta(minutes=1)  # écart toléré entre l'horloge du bot et celle du jeu
ROW_TIME_RE = re.compile(r"^(\d{2})/(\d{2}) (\d{2}):(\d{2})$")
FULL_TIME_RE = re.compile(r"^(\d{2})/(\d{2})/(\d{4}) (\d{2}):(\d{2})$")
SUBJECT_RE = re.compile(r"^Rapport de (?:sonde|drone)\s*:\s*(.+)$", re.I)

# Lignes du courrier : planète, adresse, heure (les rapports les plus récents d'abord).
INBOX_JS = r"""() => {
  const text = (e) => (e ? (e.textContent || '').replace(/\s+/g, ' ').trim() : '');
  return [...document.querySelectorAll('.message-inbox-row')].filter((r) => r.getClientRects().length).map((r) => ({
    planet: text(r.querySelector('.message-inbox-target')), address: text(r.querySelector('.message-inbox-coordinates')),
    time: text(r.querySelector('time')), label: text(r.querySelector('.sr-only')) }));
}"""

# Kael n'affiche initialement que quinze rapports. Limiter le clic à la messagerie ouverte.
MARK_MORE_JS = r"""(attribute) => {
  let box = document.querySelector('.message-inbox-row');
  while (box && box !== document.body) {
    const more = [...box.querySelectorAll('button')].find(b => b.getClientRects().length &&
      !b.disabled && /^charger plus$/i.test(b.textContent.trim()));
    if (more) {
      more.setAttribute(attribute, '1');
      return true;
    }
    if (box.querySelector('.message-banner-title')) break;
    box = box.parentElement;
  }
  return false;
}"""

# Un nouveau courrier peut avoir décalé les lignes depuis la lecture de la liste.
MARK_ROW_JS = r"""([expected, attribute]) => {
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  const text = e => (e?.textContent || '').replace(/\s+/g, ' ').trim();
  const row = [...document.querySelectorAll('.message-inbox-row')].find(r => r.getClientRects().length &&
    text(r.querySelector('.message-inbox-coordinates')) === expected.address &&
    text(r.querySelector('.message-inbox-target')) === expected.planet &&
    text(r.querySelector('time')) === expected.time);
  const button = row && row.querySelector('.message-inbox-open');
  if (!button) return false;
  button.setAttribute(attribute, '1');
  return true;
}"""

# Rapport affiché dans le lecteur : sujet, date, identifiant, ressources (étiquette et valeur de chaque ligne).
READER_JS = r"""() => {
  const text = (e) => (e ? (e.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const subject = document.querySelector('.message-reader-subject');
  if (!subject || !subject.getClientRects().length) return null;
  const ids = [...document.querySelectorAll('.message-reader-identifiers > span')].map((s) => [text(s.querySelector('span')), text(s.querySelector('code'))]);
  const report = ids.find(([label]) => /^Rapport$/i.test(label));
  const message = ids.find(([label]) => /^Message$/i.test(label));
  const lines = [...document.querySelectorAll('dl.message-report-resources > div')].map((d) => ({ label: text(d.querySelector('dt')), value: text(d.querySelector('dd')) }));
  const noAccess = [...document.querySelectorAll('body *')].some((e) => e.getClientRects().length && text(e).length < 60 && /Acc[èe]s\s*:\s*0\s*\/\s*\d+/i.test(text(e)));
  return { subject: text(subject), date: text(document.querySelector('.message-reader-date time')), report: report?.[1] || (message?.[1] ? 'message:' + message[1] : ''), lines, noAccess };
}"""

# Croix « Fermer » de la fenêtre « Communication » (cherchée à partir de son titre).
MARK_MAIL_CLOSE_JS = r"""(attribute) => {
  let box = [...document.querySelectorAll('.message-banner-title')].find((h) => h.getClientRects().length);
  while (box) {
    const b = [...box.querySelectorAll('button')].find((x) => x.getClientRects().length && x.getAttribute('aria-label') === 'Fermer');
    if (b) { b.setAttribute(attribute, '1'); return true; }
    box = box.parentElement;
  }
  return false;
}"""


def parse_row_time(text: str, now: datetime) -> datetime | None:
    """« 06/12 09:54 » (sans année : celle d'aujourd'hui, reculée d'un an si la date tombe dans le futur) → datetime français."""
    match = ROW_TIME_RE.match(" ".join((text or "").split()))
    if not match:
        return None
    day, month, hour, minute = (int(v) for v in match.groups())
    try:
        found = datetime(now.year, month, day, hour, minute, tzinfo=TIMEZONE)
        return found.replace(year=now.year - 1) if found > now.replace(second=59) else found
    except ValueError:
        return None


def parse_full_time(text: str) -> datetime | None:
    match = FULL_TIME_RE.match(" ".join((text or "").split()))
    if not match:
        return None
    day, month, year, hour, minute = (int(v) for v in match.groups())
    try:
        return datetime(year, month, day, hour, minute, tzinfo=TIMEZONE)
    except ValueError:
        return None


def subject_planet(subject: str) -> str:
    """« Rapport de sonde : Aster-Songe-205 4 » → « Aster-Songe-205 4 » (vide si ce n'est pas un rapport)."""
    match = SUBJECT_RE.match(" ".join((subject or "").split()))
    return match[1].strip() if match else ""


def is_new(row: dict, launched: datetime, now: datetime) -> bool:
    """Le rapport date d'après le lancement (le jeu date à la minute : on compare à la minute du lancement, à une minute d'écart près)."""
    stamp = parse_row_time(row.get("time", ""), now)
    return stamp is not None and stamp >= launched.replace(second=0, microsecond=0) - CLOCK_MARGIN


def fresh_rows(rows: list[dict], address: str, launched: datetime, now: datetime) -> list[int]:
    """Indices des lignes de cette adresse postérieures au lancement (la plus récente d'abord, comme dans le jeu)."""
    return [i for i, row in enumerate(rows) if row.get("address") == address and is_new(row, launched, now)]


def read_resources(lines: list[dict], read_amount) -> dict | None:
    """Fer, Cristal, Éther d'après les lignes du rapport : par étiquette si elle est lisible, sinon dans l'ordre du jeu.
    None si un montant est illisible (on ne devine pas)."""
    by_label = {line["label"].strip(): line["value"] for line in lines}
    values = [by_label[r] for r in RESOURCES] if all(r in by_label for r in RESOURCES) else [ln["value"] for ln in lines]
    if len(values) != len(RESOURCES):
        return None
    amounts = [read_amount(v) for v in values]
    if any(a is None for a in amounts):
        return None
    return {r: int(a) for r, a in zip(RESOURCES, amounts)}

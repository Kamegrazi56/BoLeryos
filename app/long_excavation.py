"""« Longue fouille pendant sommeil » : la dernière Fouille avant une pause du planning est allongée pour finir au plus près
du réveil du bot (GRAZI-150).

Exemple : le bot s'arrête à 23 h et se réveille à 10 h, les Fouilles sont réglées sur 3 h. La Fouille lancée à 22 h 20 aurait fini
à 1 h 20 : le bot en lance une de 12 h, qui finit vers 10 h 20.

Le jeu n'offre que quelques durées (3, 6, 12 ou 24 h) : le bot choisit, parmi celles qui sont au moins aussi longues que la
durée réglée, celle dont la fin tombe le plus près de l'heure de réveil. Les heures de plage utilisées sont celles que le bot
suivra réellement (décalages aléatoires du planning compris : le tirage est fixe pour une plage donnée).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from . import planning


def sleep_after(settings: dict, now: datetime) -> tuple[datetime, datetime] | None:
    """(début de la pause, réveil) de la prochaine pause du planning, quand `now` est dans une plage. None : planning sans
    effet, bot déjà hors plage, ou aucune plage à venir. Les plages qui se touchent ou se chevauchent ne font qu'une."""
    if not settings.get("enabled"):
        return None
    spans = planning.windows(settings, now.date() - timedelta(days=1), planning.LOOKAHEAD_DAYS)
    ends = [end for start, end in spans if start <= now < end]
    if not ends:
        return None
    until = max(ends)
    grew = True
    while grew:  # une plage qui commence avant la fin de la pause prolonge la plage en cours
        grew = False
        for start, end in spans:
            if start <= until < end:
                until, grew = end, True
    wakes = [start for start, _ in spans if start > until]
    return (until, min(wakes)) if wakes else None


def longer_duration(base: int, durations: tuple[int, ...], now: datetime, delay_min: int, settings: dict) -> tuple[int, datetime] | None:
    """(durée allongée en heures, réveil) pour une Fouille lancée à `now`, ou None quand rien ne change : la Fouille réglée
    se termine et laisse de la place pour une relance avant la pause, ou la durée réglée est déjà la plus proche du réveil.
    Une égalité est tranchée en faveur de la durée la plus courte."""
    sleep = sleep_after(settings, now)
    if sleep is None:
        return None
    until, wake = sleep
    if now + timedelta(hours=base, minutes=delay_min) < until:
        return None  # la relance (fin + délai minimal) tombe encore dans la plage : ce n'est pas la dernière Fouille
    candidates = [d for d in durations if d >= base]
    best = min(candidates, key=lambda d: (abs(now + timedelta(hours=d) - wake), d))
    return (best, wake) if best != base else None

"""Comportement « humain » : délais courts et aléatoires, déplacement de la souris, frappe touche par touche.

Désactivable avec `human_mode=False` (utilisé par les tests pour aller vite).
"""

from __future__ import annotations

import asyncio
import random

from playwright.async_api import Locator, Page

from . import interruptions
from .config import Settings
from .step_clock import StepClock, lap


# Pause entre deux actions choisie par instance dans Réglages › Compte et univers (clé : dossier de données de l'instance).
_ACTION_DELAYS: dict[str, tuple[float, float]] = {}


def set_action_delay(data_dir: str, low: float, high: float) -> None:
    _ACTION_DELAYS[data_dir] = (low, high)


async def think(s: Settings, delay: tuple[float, float] | None = None) -> None:
    """Pause de « réflexion » entre deux actions.

    Durée aléatoire dans `delay` (minimum, maximum) s'il est donné, sinon dans le réglage de l'instance (Réglages › Compte et univers), à défaut [human_delay_min, human_delay_max].
    """
    if s.human_mode:
        chosen = _ACTION_DELAYS.get(s.data_dir or "")
        low, high = delay or chosen or (s.human_delay_min, s.human_delay_max)
        await asyncio.sleep(random.uniform(low, high))


async def micro(s: Settings) -> None:
    """Très courte pause (entre le déplacement de la souris et le clic, etc.)."""
    if s.human_mode:
        await asyncio.sleep(random.uniform(0.05, 0.2))


async def move_mouse_randomly(page: Page) -> None:
    """Place la souris à un endroit quelconque de la page (au lieu du coin supérieur gauche)."""
    await page.mouse.move(random.uniform(200, 900), random.uniform(150, 600))


# Vrai si l'élément visible au point (x, y) est l'élément lui-même ou l'un de ses descendants (rien ne le masque).
_HIT_JS = "(e, p) => { const t = document.elementFromPoint(p[0], p[1]); return !!t && e.contains(t); }"
_IS_BUTTON_JS = "e => e.tagName === 'BUTTON' || e.getAttribute('role') === 'button'"
# Autres points essayés quand le premier tombe sur autre chose (fractions de la largeur et de la hauteur de l'élément).
_FALLBACK_POINTS = ((0.5, 0.5), (0.25, 0.3), (0.75, 0.3), (0.25, 0.7), (0.75, 0.7))


async def _reachable_point(locator: Locator, box: dict) -> tuple[float, float] | None:
    """Premier point de l'élément que la souris atteint vraiment (le jeu a des barres d'outils flottantes qui masquent des boutons)."""
    candidates = [(box["x"] + box["width"] * random.uniform(0.2, 0.8), box["y"] + box["height"] * random.uniform(0.25, 0.75))]
    candidates += [(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy) for fx, fy in _FALLBACK_POINTS]
    for x, y in candidates:
        if await locator.evaluate(_HIT_JS, [x, y]):
            return x, y
    return None


# Clic rapide en UN SEUL échange avec la page (GRAZI-184) : l'élément est cliqué seulement si un point de sa boîte le touche vraiment
# (rien ne le masque). Avant, `bounding_box`, un test par point et le clic faisaient 3 à 8 échanges, ~0,6 s chacun sur un navigateur saturé.
_FAST_CLICK_JS = """e => {
  const r = e.getBoundingClientRect();
  if (!r.width || !r.height) return false;
  for (const [fx, fy] of [[0.5, 0.5], [0.25, 0.3], [0.75, 0.3], [0.25, 0.7], [0.75, 0.7]]) {
    const t = document.elementFromPoint(r.x + r.width * fx, r.y + r.height * fy);
    if (t && e.contains(t)) { e.click(); if (typeof e.focus === 'function') e.focus(); return true; }
  }
  return false;
}"""


async def _click_by_code(locator: Locator, clock: StepClock | None) -> bool:
    """Vrai si l'élément, visible et atteignable, a reçu son clic ; faux : l'appelant fait un clic normal à la souris."""
    clicked = bool(await locator.evaluate(_FAST_CLICK_JS))
    lap(clock, "clic : clic par le code" if clicked else "clic : élément non atteignable")
    return clicked


async def _locate(locator: Locator, clock: StepClock | None) -> tuple[dict | None, tuple[float, float] | None]:
    """Boîte de l'élément (après défilement si besoin) et point que la souris atteint vraiment."""
    await locator.scroll_into_view_if_needed()
    lap(clock, "clic : défilement")
    box = await locator.bounding_box()
    point = await _reachable_point(locator, box) if box else None
    lap(clock, "clic : point atteignable")
    return box, point


async def click(page: Page, locator: Locator, s: Settings, clock: StepClock | None = None, fast: bool = False) -> None:
    """Déplace la souris progressivement vers un point aléatoire de l'élément, puis clique.

    Ferme d'abord une éventuelle fenêtre du jeu (ex. « Journal de développement ») qui intercepterait le clic.
    Si un autre élément du jeu masque tout l'élément (barre d'outils flottante, barre du bas…), le clic tomberait à côté :
    dans ce cas, un bouton est activé au clavier (focus puis Entrée), comme le ferait un utilisateur qui tabule jusqu'à lui.

    `clock` : chronomètre facultatif (GRAZI-176) pour voir où passent les secondes d'un clic.
    `fast` (GRAZI-176) : le déplacement de la souris prenait ~2 s par clic sur Asterion. Si l'élément est déjà visible et atteignable,
    le clic est envoyé directement à l'élément par le code de la page (`element.click()`), sans souris ni défilement ; sinon, clic normal.
    GRAZI-184 : ce clic rapide se fait en un seul échange avec la page (sur Kael, un clic prenait 6 à 25 s avec une dizaine d'échanges)."""
    if fast:  # un élément atteignable n'est masqué par aucune fenêtre : inutile de les chercher avant
        if await _click_by_code(locator, clock):
            return  # sinon : masqué ou hors écran, clic normal ci-dessous (qui ferme d'abord les fenêtres gênantes)
    await interruptions.dismiss(page)
    lap(clock, "clic : fenêtres gênantes")
    box, point = await _locate(locator, clock)
    if box is None:
        await locator.click()
        return
    if point is None:
        await micro(s)
        await locator.focus()
        if await locator.evaluate(_IS_BUTTON_JS):
            await page.keyboard.press("Enter")
        return
    x, y = point
    await page.mouse.move(x, y, steps=random.randint(10, 25))
    lap(clock, "clic : déplacement souris")
    await micro(s)
    await page.mouse.click(x, y, delay=random.randint(40, 120))
    lap(clock, "clic : clic")


async def type_text(page: Page, text: str, s: Settings) -> None:
    """Tape le texte caractère par caractère, avec un rythme irrégulier."""
    await interruptions.dismiss(page)
    for char in text:
        await page.keyboard.type(char)
        if s.human_mode:
            delay = random.uniform(s.key_delay_min, s.key_delay_max)
            if random.random() < 0.06:  # hésitation occasionnelle
                delay += random.uniform(0.2, 0.5)
            await asyncio.sleep(delay)


async def paste_text(page: Page, text: str) -> None:
    """Colle le texte d'un coup (comme un copier-coller) au lieu de le taper touche par touche."""
    await interruptions.dismiss(page)
    await page.keyboard.insert_text(text)

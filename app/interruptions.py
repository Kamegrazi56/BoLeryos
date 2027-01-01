"""Fenêtres du jeu qui peuvent apparaître à tout moment et masquer la page (ex. « Journal de développement »).

Deux protections se complètent :
- un gestionnaire Playwright (`add_locator_handler`) ferme la fenêtre dès qu'elle bloque une action du bot ;
- `dismiss()` est appelée avant chaque action et chaque lecture (clics, frappes, surveillance des attaques),
  car les clics à la souris (`page.mouse`) ne déclenchent pas le gestionnaire.

Une veille de fond (`_watch`) refait la même vérification toutes les secondes, même quand le bot n'agit pas
(attente, lecture, pause entre deux actions) : une annonce qui apparaît « n'importe quand » est donc fermée en
quelques secondes. Un verrou par page évite que la veille et une action ferment la même fenêtre en même temps
(le second clic tomberait sur le jeu, sous la fenêtre déjà fermée).

Pour fermer, on n'utilise AUCUN `locator` : toute opération sur un élément de la fenêtre déclencherait le
gestionnaire (« intercepting action »), qui la fermerait avant l'opération et la ferait échouer. Les croix sont
cliquées à la souris. Pour « Plus tard », la vérification du libellé et le clic se font dans le même échange.

Pour traiter une autre fenêtre précise, ajouter une ligne à `INTERRUPTIONS`. Toute AUTRE annonce du jeu (même
« transmission » avec sa croix « Fermer la transmission », ex. « Rattrapage galactique ») est fermée sans être listée :
voir `TRANSMISSION_CLOSE`. Les fenêtres que le bot ouvre lui-même (Piliers, Espionnage, modèles, confirmations) n'ont pas
cette croix et ne sont donc jamais fermées par erreur.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable
from dataclasses import dataclass

from playwright.async_api import Locator, Page

GONE_TIMEOUT_MS = 2_000
WATCH_INTERVAL_S = 1.0  # fréquence de la veille de fond
MAX_PER_PASS = 4  # annonces empilées fermées au plus par passage (évite toute boucle sans fin)

# Croix des annonces du jeu (« transmissions »), relevée sur le vrai jeu le 2026-11-22 (« Rattrapage galactique »).
TRANSMISSION_CLOSE = 'button[aria-label="Fermer la transmission"]'
_TRANSMISSION_DIALOG = f'[role="dialog"]:has({TRANSMISSION_CLOSE})'

# Centre du bouton de fermeture de la fenêtre si elle est visible, sinon null.
_FIND_CLOSE_JS = """([dialog, close]) => {
  const el = document.querySelector(dialog);
  if (!el || !el.getClientRects().length) return null;
  const button = el.querySelector(close);
  if (!button) return null;
  const r = button.getBoundingClientRect();
  return r.width && r.height ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null;
}"""
# Un clic par coordonnées risquerait de toucher « Activer » si l'invitation bouge entre la lecture et le clic.
_CLICK_BY_TEXT_JS = r"""([dialog, close, text]) => {
  const box = document.querySelector(dialog);
  if (!box || box.getAttribute('aria-busy') === 'true') return false;
  const matches = [...box.querySelectorAll(close)].filter(
    b => b.textContent.replace(/\s+/g, ' ').trim() === text
  );
  if (matches.length !== 1) return false;
  const button = matches[0];
  if (button.matches(':disabled, [aria-disabled="true"]')) return false;
  if (!button.checkVisibility({checkOpacity: true, checkVisibilityCSS: true})) return false;
  const r = button.getBoundingClientRect();
  const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  if (!r.width || !r.height || !button.contains(top)) return false;
  button.click();
  return true;
}"""
# Première annonce visible (fenêtre avec la croix des transmissions) : son titre et le centre de la croix.
_FIND_ANY_JS = """(close) => {
  for (const el of document.querySelectorAll('[role="dialog"]')) {
    if (!el.getClientRects().length) continue;
    const button = el.querySelector(close);
    if (!button) continue;
    const r = button.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const x = r.x + r.width / 2, y = r.y + r.height / 2;
    const top = document.elementFromPoint(x, y);  // une annonce empilée par-dessus masque la croix : on ferme d'abord celle du dessus
    if (top && button.contains(top)) return { x, y, label: el.getAttribute('aria-label') || '' };
  }
  return null;
}"""
# Vrai tant que la croix donnée est encore visible dans une fenêtre portant ce titre.
_ANY_GONE_JS = """([close, label]) => ![...document.querySelectorAll('[role="dialog"]')].some(
  (el) => el.getClientRects().length && (el.getAttribute('aria-label') || '') === label && el.querySelector(close)
)"""
# Vrai s'il existe au moins une fenêtre visible qui pourrait être traitée (GRAZI-184). Un seul échange avec la page remplace les
# cinq lectures de `dismiss` quand il n'y a rien à fermer, cas de loin le plus fréquent : chaque échange coûtait ~0,6 s sur un navigateur saturé.
_ANY_DIALOG_JS = "(sels) => sels.some((s) => [...document.querySelectorAll(s)].some((el) => el.getClientRects().length))"
_IS_GONE_JS = "(dialog) => { const el = document.querySelector(dialog); return !el || !el.getClientRects().length; }"
# Texte affiché par la fenêtre (null si elle n'est pas visible) : lu avant la fermeture quand quelqu'un en a besoin.
_READ_TEXT_JS = """(dialog) => {
  const el = document.querySelector(dialog);
  return el && el.getClientRects().length ? (el.innerText || el.textContent || '').trim() : null;
}"""


@dataclass(frozen=True)
class Interruption:
    name: str
    dialog: str  # sélecteur CSS de la fenêtre (précis : le jeu a d'autres `role=dialog`, dont un panneau caché)
    close: str  # sélecteur CSS du bouton de fermeture, cherché à l'intérieur de la fenêtre
    read: bool = False  # vrai : le texte est donné au lecteur de la page (`install(on_read=…)`) AVANT la fermeture ; la fenêtre
    # n'est fermée que si le lecteur répond « oui » (sinon elle reste, comme avant)
    close_text: str | None = None  # libellé exact quand le bouton n'a pas de sélecteur distinctif


DEVLOG = Interruption(
    name="Journal de développement",
    dialog='[role="dialog"][aria-modal="true"][aria-label*="Devlog" i]',
    close='button[aria-label="Fermer"]',
)
# Annonce « Votre empire vous accompagne sur Steam » (relevée sur le vrai jeu le 2026-11-21) : elle s'affiche quelques
# secondes après CHAQUE chargement de page et avale les clics du bot (ex. « Gérer les Piliers » ne s'ouvrait pas).
STEAM = Interruption(
    name="Annonce Steam",
    dialog='[role="dialog"][aria-label*="Steam" i]',
    close='button[aria-label="Fermer la transmission"]',
)
# Annonce « Vos packs sont arrivés à leur terme » (relevée sur la production le 2026-11-21) : même type de fenêtre, elle
# bloque les lectures tant qu'elle est ouverte. On ne clique que sur la croix, jamais sur « Réactiver mes packs ».
PACKS_EXPIRED = Interruption(
    name="Annonce des packs expirés",
    dialog='[role="dialog"][aria-label*="packs sont arrivés" i]',
    close='button[aria-label="Fermer la transmission"]',
)
# Pop-up « Nouvelle vague détectée » de l'événement Ruée de Ruines (relevé sur le vrai jeu le 2026-12-02) : la croix a pour
# libellé « Fermer l’alerte ». Le bot la lit puis la ferme seulement si le recyclage des ruines est activé.
WAVE = Interruption(
    name="Annonce de vague de ruines",
    dialog='[aria-label*="Nouvelle vague" i]',
    close='button[aria-label^="Fermer l"]',
    read=True,
)
# « Gardez le contact avec … » sur Kael. La vague de ruines propose elle aussi « Plus tard ».
PUSH_PROMPT = Interruption(
    name="Invitation à activer les notifications",
    dialog='aside.push-notification-prompt[aria-label="Invitation à activer les notifications"]',
    close="button",
    close_text="Plus tard",
)
INTERRUPTIONS: tuple[Interruption, ...] = (DEVLOG, STEAM, PACKS_EXPIRED, WAVE, PUSH_PROMPT)

# Toute fenêtre traitée par `dismiss` correspond à l'un de ces sélecteurs (les annonces non listées sont des `role="dialog"`).
_DIALOG_SELECTORS = ['[role="dialog"]', *(item.dialog for item in INTERRUPTIONS)]

# Rappel (journal du bot) enregistré par page ; la page disparaît, l'entrée aussi.
_callbacks: weakref.WeakKeyDictionary[Page, Callable[[str], None]] = weakref.WeakKeyDictionary()
# Lecteur de texte par page : reçoit le texte d'une fenêtre à lire ; répond True pour qu'elle soit fermée.
_readers: weakref.WeakKeyDictionary[Page, Callable[[str, str], bool]] = weakref.WeakKeyDictionary()


_locks: weakref.WeakKeyDictionary[Page, asyncio.Lock] = weakref.WeakKeyDictionary()
_watchers: set[asyncio.Task] = set()  # références fortes : une tâche sans référence peut être détruite en cours de route


def _lock(page: Page) -> asyncio.Lock:
    lock = _locks.get(page)
    if lock is None:
        lock = _locks[page] = asyncio.Lock()
    return lock


def _notify(page: Page, name: str) -> None:
    callback = _callbacks.get(page)
    if callback is not None:
        callback(name)


async def _read_allows_close(page: Page, item: Interruption) -> bool:
    """Donne le texte de la fenêtre au lecteur de la page ; sans lecteur ou s'il refuse, la fenêtre reste ouverte."""
    reader = _readers.get(page)
    if reader is None:
        return False
    text = await page.evaluate(_READ_TEXT_JS, item.dialog)
    if text is None:
        return False
    try:
        return bool(reader(item.name, text))
    except Exception:  # noqa: BLE001 - un lecteur en panne ne doit jamais bloquer les actions du bot
        return False


async def _click_close(page: Page, item: Interruption) -> bool:
    if item.close_text is not None:
        return bool(await page.evaluate(_CLICK_BY_TEXT_JS, [item.dialog, item.close, item.close_text]))
    point = await page.evaluate(_FIND_CLOSE_JS, [item.dialog, item.close])
    if point is None:
        return False
    if item.read and not await _read_allows_close(page, item):
        return False
    await page.mouse.click(point["x"], point["y"])
    return True


async def _close(page: Page, item: Interruption) -> bool:
    """Ne signale une fermeture qu'après la disparition de la fenêtre."""
    try:
        async with _lock(page):  # si un autre appel a déjà fermé la fenêtre, pas de second clic
            if not await _click_close(page, item):
                return False
            await page.wait_for_function(_IS_GONE_JS, arg=item.dialog, timeout=GONE_TIMEOUT_MS)
    except Exception:  # noqa: BLE001 - déjà fermée, page en navigation… : l'action du bot continue
        return False
    _notify(page, item.name)
    return True


async def _close_any_transmission(page: Page) -> str | None:
    """Ferme une annonce du jeu non listée ; retourne son titre, ou None s'il n'y en a pas (ou si elle résiste)."""
    try:
        async with _lock(page):
            found = await page.evaluate(_FIND_ANY_JS, TRANSMISSION_CLOSE)
            if found is None:
                return None
            await page.mouse.click(found["x"], found["y"])
            await page.wait_for_function(
                _ANY_GONE_JS, arg=[TRANSMISSION_CLOSE, found["label"]], timeout=GONE_TIMEOUT_MS
            )
    except Exception:  # noqa: BLE001 - déjà fermée, page en navigation… : l'action du bot continue
        return None
    name = found["label"] or "Annonce du jeu"
    _notify(page, name)
    return name


async def _dialog_visible(page: Page) -> bool:
    """Faux seulement quand aucune fenêtre n'est affichée (ou que la page est fermée, en navigation…) : rien à fermer."""
    try:
        return bool(await page.evaluate(_ANY_DIALOG_JS, _DIALOG_SELECTORS))
    except Exception:  # noqa: BLE001 - même règle que `_close` : jamais d'erreur, l'action du bot continue
        return False


async def dismiss(page: Page) -> list[str]:
    """Ferme les fenêtres gênantes visibles ; retourne les noms de celles qui ont été fermées. Ne lève jamais d'erreur."""
    if not await _dialog_visible(page):
        return []
    names = [item.name for item in INTERRUPTIONS if await _close(page, item)]
    for _ in range(MAX_PER_PASS):
        name = await _close_any_transmission(page)
        if name is None:
            break
        names.append(name)
    return names


async def _watch(page: Page) -> None:
    """Veille de fond : ferme toute fenêtre gênante, à tout moment, jusqu'à la fermeture de la page."""
    while not page.is_closed():
        await asyncio.sleep(WATCH_INTERVAL_S)
        await dismiss(page)  # ne lève jamais d'erreur


async def install(page: Page, on_closed: Callable[[str], None] | None = None,
                  on_read: Callable[[str, str], bool] | None = None) -> None:
    """Enregistre les gestionnaires sur la page ; `on_closed(nom)` est appelé à chaque fermeture. `on_read(nom, texte)` lit
    le texte des fenêtres à lire (`Interruption.read`) avant leur fermeture et répond True pour qu'elles soient fermées."""
    if on_closed is not None:
        _callbacks[page] = on_closed
    if on_read is not None:
        _readers[page] = on_read
    for item in INTERRUPTIONS:

        async def handler(_dialog: Locator, item: Interruption = item) -> None:
            await _close(page, item)

        # Une vague ignorée ou un bouton « Plus tard » indisponible ne doit pas bloquer une action ailleurs.
        await page.add_locator_handler(page.locator(item.dialog), handler, no_wait_after=item.read or item.close_text is not None)

    async def any_handler(_dialog: Locator) -> None:
        await _close_any_transmission(page)

    await page.add_locator_handler(page.locator(_TRANSMISSION_DIALOG), any_handler)

    task = asyncio.ensure_future(_watch(page))
    _watchers.add(task)
    task.add_done_callback(_watchers.discard)

"""Motifs de blocage communs. Ne jamais journaliser de trace brute ni de paramètres de connexion."""

from pathlib import Path

from playwright.async_api import Error as PlaywrightError, Page

from .planets import GameUiError, Interrupted


def technical_error(exc: Exception, step: str) -> str:
    """Ne retenir que le dernier emplacement dans le bot, sans arguments ni chemins locaux."""
    frame = exc.__traceback__
    location = ""
    while frame:
        module = frame.tb_frame.f_globals.get("__name__", "")
        if module.startswith("app."):
            location = f" dans {Path(frame.tb_frame.f_code.co_filename).name}, ligne {frame.tb_lineno}"
        frame = frame.tb_next
    if isinstance(exc, (GameUiError, Interrupted)):
        reason = str(exc)
    elif isinstance(exc, TimeoutError) or type(exc).__name__ == "TimeoutError":
        reason = "délai de réponse dépassé"
    elif isinstance(exc, PermissionError):
        reason = "accès refusé"
    elif isinstance(exc, ConnectionError):
        reason = "connexion impossible ou interrompue"
    else:
        reason = "cause précise inconnue"
    return f"{step} — {reason} ({type(exc).__name__}){location}"


def disabled_reason(costs: dict, stocks: dict, reason: str) -> str:
    """Les coûts et le stock doivent provenir de la même planète."""
    facts = []
    for key, price in costs.items():
        stock = stocks.get(key)
        if price is None or stock is None:
            facts.append(f"{key} — {'coût' if price is None else 'stock'} illisible")
        elif stock < price:
            facts.append(f"{key} disponible {stock:.15g}/{price:.15g}, manque {price - stock:.15g}")
    return " ; ".join([reason, *facts]) if facts else f"{reason}, aucune autre cause établie"


async def launch_reason(page: Page, script: str) -> str:
    """Ne pas confondre un bouton désactivé et un refus explicite du jeu."""
    try:
        state = await page.evaluate(script)
    except PlaywrightError:
        return "état du lancement illisible"
    if not state:
        return "état du lancement illisible"
    seen = " ; ".join(state["buttons"] + state["facts"])
    return f"indications du jeu — {seen}" if seen else "aucun motif lisible dans le jeu"

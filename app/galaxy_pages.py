"""Pages de la galaxie, parfois reçues avant le défilement du bot."""

import asyncio
import time
from collections.abc import Awaitable, Callable

from playwright.async_api import Error, Response


async def read_page(response: Response) -> dict | None:
    """Conserve le curseur de la requête, absent de la réponse du jeu."""
    try:
        request = response.request.post_data_json
        data = await response.json()
    except (Error, ValueError, TypeError):
        return None
    if not isinstance(request, dict) or not isinstance(data, dict) or not isinstance(data.get("objects"), list):
        return None
    if data.get("success") is False:
        return None
    return {**data, "_after": request.get("afterRef")}


def matching_page(portions: list[asyncio.Future], projection: dict, after: str) -> dict | None:
    for future in reversed(portions):
        if not future.done() or future.cancelled():
            continue
        page = future.result()
        if not page or page.get("_after") != after:
            continue
        if all(page.get(key) == projection.get(key) for key in ("windowId", "generation")):
            return page
    return None


async def next_page(portions: list[asyncio.Future], projection: dict, after: str, seen: set[str],
                    scroll: Callable[[], Awaitable[None]], seconds: float) -> dict | None:
    """Ne pas redemander une page déjà livrée, même si plusieurs arrivent ensemble."""
    if not isinstance(after, str) or after in seen:
        return None  # Une boucle de pagination ne doit pas compter deux fois les mêmes sites.
    seen.add(after)
    # Sans identifiant complet, seules les réponses au défilement en cours sont utilisables.
    start = 0 if projection.get("windowId") and projection.get("generation") is not None else len(portions)
    for _ in range(2):
        page = matching_page(portions[start:], projection, after)
        if page is not None:
            return page
        await scroll()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            page = matching_page(portions[start:], projection, after)
            if page is not None:
                return page
            await asyncio.sleep(0.1)
    return matching_page(portions[start:], projection, after)


def review(objects: list, view: dict, readable: bool) -> list[dict]:
    """Une référence peut réapparaître en début de page. Garder les objets sans référence."""
    seen: set[str] = set()
    rows = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        ref = obj.get("ref")
        if isinstance(ref, str) and ref:
            if ref in seen:
                continue
            seen.add(ref)
        rows.append(obj)
    view.update(objects=len(rows), free_read=sum(row.get("kind") == "FREE_SLOT" for row in rows))
    if not readable or (view["total"] is not None and view["total"] != len(rows)):
        view["truncated"] = True
    return rows

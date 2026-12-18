"""Scan des Errants : ce que le bot lit et clique dans le jeu (la mise en forme du relevé est dans `errants.py`).

Relevé sur le vrai jeu (2026-12-02, Asterion) :
  - Galaxie › onglet « Secteurs » : listes « Secteur » (A–Z) et « Sous-zone » ; elles suivent le menu « Filtres » (case
    « Planètes Errants ») ; la liste se charge 25 lignes par 25 (« Afficher la suite ») ;
  - ligne d'Errant (`.continuous-inspector__list-row`) : avatar (image dont le nom commence par la faction : `noctes-01-…`),
    « Nom [AI] », puis « Planète · Adresse » ; un clic sur le NOM ouvre la fiche du joueur (fenêtre) : le bot ne le fait jamais ;
    un clic sur « Planète · Adresse » ouvre l'onglet « Planète sélectionnée » : adresse (`p.continuous-inspector__address`),
    propriétaire (`.continuous-inspector__profile-name strong`) et « Points du joueur » (`.continuous-inspector__points strong`) ;
  - le premier clic sur « Planète · Adresse » ouvre parfois « Ensemble » au lieu de la fiche : un second clic suffit ;
  - le retour par l'onglet « Secteurs » garde le secteur et la sous-zone mais ramène la liste à ses 25 premières lignes ;
  - une consultation de secteur laissée ouverte « expire » : message et bouton « Recharger ».
Le bot ne fait que lire : aucun envoi de flotte, de drone ni de sonde.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from playwright.async_api import Error as PlaywrightError

from . import human
from .errant_calibration import Calibration
from .errants import add_row, describe_error, parse_name, parse_points, parse_row
from .planets import GameUiError, Interrupted
from .planning import TIMEZONE

ERRANT_FILTER = "Planètes Errants"
SECTOR_SELECT, SUBZONE_SELECT = "Secteur", "Sous-zone"
MORE_LABEL, RELOAD_LABEL = "Afficher la suite", "Recharger"
MAX_MORE_CLICKS = 80  # 25 lignes par page : 2 000 lignes au plus par sous-zone
MAX_RELOADS = 3
MAX_STEP_TRIES = 3  # essais d'une étape du scan (secteur, sous-zone) avant d'abandonner : un raté du navigateur n'arrête plus tout
RECOVER_PAUSE_SECONDS = 3.0
PANEL_WAIT_SECONDS = 4.0
READ_FAILURES_LIMIT = 5  # lectures de points ratées de suite : le jeu ne répond plus comme prévu, le scan s'arrête
MARK = "data-bot-errant"
TIMER_SECONDS = 20.0
GAME_WAIT_SECONDS = 300.0  # hors planning : temps laissé au jeu pour se rouvrir (session gardée, parfois reconnexion)
GAME_POLL_SECONDS = 2.0

# Lignes d'Errants de la liste (nom, ligne « Planète · Adresse », faction d'après l'avatar) et titre « N éléments visibles ».
ROWS_JS = r"""() => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const out = [];
  for (const row of document.querySelectorAll('.continuous-inspector__list-row')) {
    const buttons = [...row.querySelectorAll('button')].map(text);
    const name = buttons.find((t) => /\[AI\]$/.test(t));
    const line = buttons.find((t) => /·\s*[A-Z]\d{2} \d{2} \d{2}$/.test(t));
    if (!name || !line) continue;
    const avatar = row.querySelector('img');
    const file = avatar ? (avatar.getAttribute('src') || '').split('?')[0].split('/').pop().toLowerCase() : '';
    out.push({ name, line, faction: (/^(noctes|veyrs|haldens)-/.exec(file) || [])[1] || '' });
  }
  const head = [...document.querySelectorAll('.continuous-inspector__title h1')].map(text)[0] || '';
  return { rows: out, head, total: document.querySelectorAll('.continuous-inspector__list-row').length };
}"""

# Marque le bouton « Planète · Adresse » de la ligne portant cette adresse (faux : ligne absente de la liste affichée).
MARK_LINE_JS = r"""([address, attribute]) => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute));
  for (const row of document.querySelectorAll('.continuous-inspector__list-row')) {
    const button = [...row.querySelectorAll('button')].find((b) => text(b).endsWith('· ' + address));
    if (button && button.getClientRects().length) { button.setAttribute(attribute, '1'); return true; }
  }
  return false;
}"""

# Clic sur « Planète · Adresse » en UN SEUL échange avec la page (GRAZI-196). Avant, la ligne était d'abord marquée puis cliquée en
# plusieurs échanges : si le jeu rafraîchissait sa liste entre-temps, la ligne marquée disparaissait et le bot attendait 30 s avant
# d'échouer (vu sur Kael : 17 fois en 47 min). Réponse : « clicked », « hidden » (ligne présente mais masquée) ou « absent ».
CLICK_LINE_JS = r"""(address) => {
  const text = (e) => (e.textContent || '').replace(/\s+/g, ' ').trim();
  for (const row of document.querySelectorAll('.continuous-inspector__list-row')) {
    const button = [...row.querySelectorAll('button')].find((b) => text(b).endsWith('· ' + address));
    if (!button || !button.getClientRects().length) continue;
    const r = button.getBoundingClientRect();
    if (!r.width || !r.height) return 'hidden';
    for (const [fx, fy] of [[0.5, 0.5], [0.25, 0.3], [0.75, 0.3], [0.25, 0.7], [0.75, 0.7]]) {
      const t = document.elementFromPoint(r.x + r.width * fx, r.y + r.height * fy);
      if (t && button.contains(t)) { button.click(); return 'clicked'; }
    }
    return 'hidden';
  }
  return 'absent';
}"""

CLEAR_JS = "(attribute) => document.querySelectorAll('[' + attribute + ']').forEach((e) => e.removeAttribute(attribute))"

# Fiche « Planète sélectionnée » : adresse, propriétaire et points du joueur.
PANEL_JS = r"""() => {
  const text = (e) => (e ? (e.textContent || '').replace(/\s+/g, ' ').trim() : '');
  const address = document.querySelector('.continuous-inspector__address');
  if (!address || !address.getClientRects().length) return null;
  return { address: text(address), owner: text(document.querySelector('.continuous-inspector__profile-name strong')),
           points: text(document.querySelector('.continuous-inspector__points strong')) };
}"""


def _now() -> str:
    return datetime.now(TIMEZONE).strftime("%H:%M:%S")


def idle_status() -> dict:
    return {"running": False, "source": "", "started": "", "finished": "", "message": "", "sector": "", "zone_done": 0,
            "zone_total": 0, "errants": 0, "planets": 0, "points_read": 0, "errors": 0, "complete": False}


class ErrantScan(Calibration):
    """Parcourt toute la carte (secteurs A–Z) et relève chaque Errant : nom, faction, points et positions."""

    feature_id = "errants"

    def __init__(self, bot, store) -> None:
        super().__init__(bot)
        self.store = store
        # La ligne « Dernier scan … » survit au redémarrage (GRAZI-296) : sans elle, on croyait le relevé effacé.
        self._status = {**idle_status(), **store.last_status(), "running": False}
        self._task: asyncio.Task | None = None
        self._timer: asyncio.Task | None = None
        self._cancel = False
        self._failures = 0
        self._why = ""  # pourquoi la dernière lecture de points a raté (pour le journal)
        self._tried: set[str] = set()  # Errants dont la lecture des points a déjà été tentée pendant ce scan
        self._refusal_day = ""  # jour où le refus du scan planifié a été noté (une ligne par jour, pas une par tick)

    # ------------------------------------------------------------------ commandes
    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> dict:
        return dict(self._status)

    def start(self, source: str = "manuel") -> str | None:
        """Lance le scan en tâche de fond ; renvoie la raison du refus, ou None. Le bot n'est pas mis sur OFF : le scan prend
        simplement la place d'un passage (verrou `bot.work`)."""
        if self.running:
            return "un scan des Errants est déjà en cours"
        reason = self.bot.supervisor.game_blocker()
        if reason and not (self.bot.planning_closed() and not self.bot._manual):
            return reason  # hors planning le jeu est fermé : ce n'est pas un refus, le scan le rouvre (`_wait_for_game`)
        self._cancel = False
        self._failures = 0
        self._tried = set()
        self._status = {**idle_status(), "running": True, "source": source, "started": _now(),
                        "message": "en attente de la fin du passage en cours"}
        if source == "planifié":
            self.store.mark_auto_done()  # entrepris : jamais relancé le même jour tout seul
        self._task = asyncio.create_task(self._run(source))
        return None

    def stop(self) -> None:
        if self.running:
            self._cancel = True
            self._status["message"] = "arrêt demandé"

    async def shutdown(self) -> None:
        for task in (self._timer, self._task):
            if task is not None and not task.done() and task is not asyncio.current_task():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self._timer = self._task = None

    async def _guard(self) -> None:
        if self._cancel:
            raise Interrupted("arrêté par l'utilisateur")
        await super()._guard()

    # ------------------------------------------------------------------ scan quotidien (une fois par jour, jamais en boucle)
    def ensure_timer(self) -> None:
        if self._timer is None or self._timer.done():
            self._timer = asyncio.create_task(self._timer_loop())

    async def _timer_loop(self) -> None:
        while True:
            await asyncio.sleep(TIMER_SECONDS)
            try:
                self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — le minuteur ne doit jamais s'arrêter sur une erreur imprévue
                self.bot.log(f"Scan des Errants : erreur du minuteur ({type(exc).__name__}).", "error")

    def tick(self) -> None:
        """Lance le scan du jour si l'heure choisie est arrivée ; refusé (jeu indisponible…) il reste en attente pendant l'heure."""
        if self.running or not self.store.auto_due():
            return
        refused = self.start("planifié")
        today = datetime.now(TIMEZONE).strftime("%Y-%m-%d")
        if refused and self._refusal_day != today:
            self._refusal_day = today
            self.bot.log(f"Scan des Errants : l'heure est arrivée mais le scan attend ({refused}).", "warn", event=True)

    # ------------------------------------------------------------------ scan
    async def _run(self, source: str) -> None:
        errants: dict[str, dict] = {}
        complete = False
        try:
            await self._wait_for_game()
            async with self.bot.work:  # jamais en même temps qu'un passage de fonctionnalité
                await self.bot.claim_bonus()
                self.bot.log(f"Scan des Errants lancé ({source}).", event=True)
                self._forget_probes()
                await self._scan(errants)
                complete = True
                self._status["message"] = "terminé"
        except Interrupted as exc:
            self._status["message"] = f"interrompu ({exc})"
        except GameUiError as exc:
            self._status["message"] = f"arrêté ({exc})"
            self.bot.log(f"Scan des Errants : {exc}.", "warn", event=True)
        except Exception as exc:  # noqa: BLE001 — une erreur imprévue ne doit pas laisser l'état « en cours »
            self._status["message"] = f"erreur ({type(exc).__name__})"
            # Le nom seul de l'erreur ne permettait pas de savoir ce qui avait lâché (GRAZI-196) : on note aussi où et pourquoi.
            self.bot.log(f"Scan des Errants : erreur imprévue — {describe_error(exc)}.", "error", event=True)
        finally:
            self._finish(errants, source, complete)

    def _forget_probes(self) -> None:
        """Un nouveau scan refait le classement : la liste des Errants retenus et la mémoire des planètes déjà sondées repartent de zéro
        (réglages et historique des séances gardés), pour que le sondage reprenne depuis le haut du nouveau classement (GRAZI-219)."""
        count = self.bot.probes.clear_probed()
        self.bot.log(f"Scan des Errants : mémoire du sondage effacée ({count} planète(s) oubliée(s)).", event=True)

    async def _wait_for_game(self) -> None:
        """Hors planning, la page du jeu est fermée : tant que le scan tourne, la supervision la rouvre (session gardée)."""
        deadline = time.monotonic() + GAME_WAIT_SECONDS
        while self.bot.supervisor.game_blocker():
            if self.bot._manual:
                raise Interrupted("contrôle manuel activé")
            if self._cancel:
                raise Interrupted("arrêté par l'utilisateur")
            if time.monotonic() > deadline:
                raise GameUiError("le jeu ne s'est pas rouvert à temps")
            self._status["message"] = "ouverture du jeu (hors planning)"
            await asyncio.sleep(GAME_POLL_SECONDS)

    def _finish(self, errants: dict[str, dict], source: str, complete: bool) -> None:
        s = self._status
        s["running"], s["finished"], s["complete"] = False, _now(), complete
        self.store.save_status(s)
        # Un scan interrompu ne remplace pas un relevé complet : on ne perd pas le classement d'avant.
        if complete or (errants and not self.store.result()["errants"]):
            self.store.save_result(list(errants.values()), source, complete)
            kept = ""
        else:
            kept = " — relevé précédent conservé" if self.store.result()["errants"] else ""
        self.bot.log(f"Scan des Errants : {s['message']} — {s['errants']} Errant(s), {s['planets']} planète(s), "
                     f"{s['errors']} erreur(s){kept}.", event=True)

    async def _scan(self, errants: dict[str, dict]) -> None:
        self._status["message"] = "ouverture de la Galaxie"
        await self._open_sectors()
        before = await self._filters([ERRANT_FILTER])
        if before is None:
            raise GameUiError("menu « Filtres » introuvable")
        previous = [name for name, checked in before if checked]  # filtres du joueur, remis à la fin
        try:
            await self._scan_sectors(errants)
            await self._calibrate_after(errants)
        finally:
            await self._restore_filters(previous)

    async def _calibrate_after(self, errants: dict[str, dict]) -> None:
        """Le relevé est complet : un arrêt pendant le calibrage ne doit pas le perdre (seul le regroupement par planète en pâtit)."""
        try:
            await self._calibrate(errants)
        except Interrupted as exc:
            self.bot.log(f"Scan des Errants : calibrage interrompu ({exc}).", "warn", event=True)

    async def _scan_sectors(self, errants: dict[str, dict]) -> None:
        sectors = await self._options(SECTOR_SELECT)
        self._status["zone_total"] = len(sectors) * len(await self._options(SUBZONE_SELECT))
        self._status["message"] = "scan en cours"
        for sector in sectors:
            self._status["sector"] = sector
            zones = await self._attempt(errants, sector, f"secteur {sector}", lambda: self._open_sector(sector))
            for zone in zones:
                await self._attempt(errants, sector, f"secteur {sector}, sous-zone {zone}", lambda: self._scan_zone(errants, zone))
                self._status["zone_done"] += 1
                self._status["errants"] = len(errants)
                self._status["planets"] = sum(len(e["planets"]) for e in errants.values())
                await self._guard()

    async def _open_sector(self, sector: str) -> list[str]:
        await self._choose(SECTOR_SELECT, sector)
        return await self._options(SUBZONE_SELECT)

    async def _scan_zone(self, errants: dict[str, dict], zone: str) -> None:
        await self._choose(SUBZONE_SELECT, zone)
        rows = await self._zone_rows()
        for row in rows:
            add_row(errants, row)
        await self._read_new_points(errants, rows)

    async def _attempt(self, errants: dict[str, dict], sector: str, label: str, step):
        """Exécute une étape ; si le navigateur lâche (délai dépassé, page rechargée…), note pourquoi, remet la Galaxie en état
        et recommence. Sans cela, une seule erreur passagère faisait perdre tout le scan (GRAZI-196, vu sur Kael)."""
        for attempt in range(1, MAX_STEP_TRIES + 1):
            try:
                return await step()
            except PlaywrightError as exc:
                self._status["errors"] += 1
                last = attempt == MAX_STEP_TRIES
                self.bot.log(f"Scan des Errants : {label}, essai {attempt}/{MAX_STEP_TRIES} raté — {describe_error(exc)}"
                             f"{'' if last else ' ; reprise.'}", "warn", event=True)
                if last:
                    raise
                await self._recover(errants, sector)

    async def _recover(self, errants: dict[str, dict], sector: str) -> None:
        """Rouvre la Galaxie, remet le seul filtre « Planètes Errants » et le secteur en cours. Les Errants dont la lecture des
        points a été coupée en route redeviennent lisibles ; un échec ici est noté, l'essai suivant dira s'il a suffi."""
        self._tried = {name for name, entry in errants.items() if entry["points"] is not None}
        try:
            await asyncio.sleep(RECOVER_PAUSE_SECONDS)
            await self._guard()
            await self._open_sectors()
            await self._filters([ERRANT_FILTER])
            await self._choose(SECTOR_SELECT, sector)
        except PlaywrightError as exc:
            self.bot.log(f"Scan des Errants : remise en état impossible — {describe_error(exc)}.", "warn", event=True)

    # ------------------------------------------------------------------ une sous-zone
    async def _list_state(self) -> tuple:
        raw = await self.page.evaluate(ROWS_JS)
        return raw["head"], tuple(f"{r['name']}|{r['line']}" for r in raw["rows"])

    async def _zone_rows(self) -> list[dict]:
        """Lignes d'Errants de la sous-zone affichée, liste entièrement chargée ; [] si la consultation reste expirée."""
        for _ in range(MAX_RELOADS + 1):
            await self._list_settled()
            if not await self._reload_if_expired():
                await self._load_whole_list()
                return await self._read_rows()
        self._status["errors"] += 1
        self.bot.log(f"Scan des Errants : consultation du secteur {self._status['sector']} expirée, sous-zone passée.", "warn", event=True)
        return []

    async def _reload_if_expired(self) -> bool:
        """Clique sur « Recharger » si le jeu dit que la consultation a expiré ; renvoie vrai s'il l'a fait."""
        button = self.page.get_by_role("button", name=RELOAD_LABEL, exact=True)
        if not await button.count() or not await button.first.is_visible():
            return False
        await self._guard()
        await human.click(self.page, button.first, self.settings, fast=True)
        await asyncio.sleep(0.5)
        return True

    async def _load_whole_list(self) -> None:
        more = self.page.get_by_role("button", name=MORE_LABEL, exact=True)
        for _ in range(MAX_MORE_CLICKS):
            if not await more.count() or not await more.first.is_visible():
                return
            await self._guard()
            await human.click(self.page, more.first, self.settings, fast=True)
            await asyncio.sleep(0.5)
        raise GameUiError("la liste des Errants ne finit pas de se charger")

    async def _read_rows(self) -> list[dict]:
        raw = await self.page.evaluate(ROWS_JS)
        rows = [r for r in (parse_row(x["name"], x["line"], x["faction"]) for x in raw["rows"]) if r]
        if len(rows) != len(raw["rows"]):
            self._status["errors"] += 1
        return rows

    # ------------------------------------------------------------------ points d'un Errant
    async def _read_new_points(self, errants: dict[str, dict], rows: list[dict]) -> None:
        """Un clic par Errant (les points sont ceux du joueur, identiques sur toutes ses planètes) : première ligne vue."""
        for row in rows:
            entry = errants[row["name"]]
            if entry["points"] is not None or row["name"] in self._tried:
                continue
            self._tried.add(row["name"])
            entry["points"] = await self._read_points(row)
            if entry["points"] is None:
                self._status["errors"] += 1
                self._failures += 1
                why = f" : {self._why}" if self._why else ""
                self.bot.log(f"Scan des Errants : points de {row['name']} illisibles ({row['address']}){why}.", "warn", event=True)
                if self._failures >= READ_FAILURES_LIMIT:
                    raise GameUiError(f"{READ_FAILURES_LIMIT} lectures de points ratées de suite")
            else:
                self._failures = 0
                self._status["points_read"] += 1
            await human.think(self.settings)

    async def _read_points(self, row: dict) -> int | None:
        """Ouvre « Planète sélectionnée » depuis la ligne, lit les points, puis revient à la liste des secteurs."""
        self._why = ""
        try:
            for _ in range(2):  # vu sur le vrai jeu : le premier clic ramène parfois sur « Ensemble » ; un second ouvre la fiche
                if not await self._click_line(row["address"]):
                    return None
                panel = await self._wait_panel(row)
                if panel:
                    points = parse_points(panel["points"])
                    self._why = "" if points is not None else "nombre de points illisible dans la fiche"
                    return points
                self._why = "fiche non affichée (délai dépassé)"
            return None
        finally:
            await self._back_to_sectors()

    async def _click_line(self, address: str) -> bool:
        """Clique sur « Planète · Adresse » ; la liste étant revenue à ses 25 premières lignes, « Afficher la suite » au besoin.
        Si la consultation du secteur a expiré entre deux lectures (vu sur Kael, GRAZI-157), « Recharger » la rouvre."""
        page = self.page
        more = page.get_by_role("button", name=MORE_LABEL, exact=True)
        reloads = hidden = 0
        for _ in range(MAX_MORE_CLICKS):
            await self._guard()
            state = await page.evaluate(CLICK_LINE_JS, address)
            if state == "clicked":
                return True
            if state == "hidden" and hidden < MAX_STEP_TRIES:  # ligne masquée (fenêtre, barre…) : clic normal, qui ferme d'abord ce qui gêne
                hidden += 1
                if await self._click_marked(address):
                    return True
                continue
            if await more.count() and await more.first.is_visible():
                await self._guard()
                await human.click(page, more.first, self.settings, fast=True)
                await asyncio.sleep(0.5)
            elif reloads < MAX_RELOADS and await self._reload_if_expired():
                reloads += 1
                await self._list_settled()
            else:
                # Au second essai, la fiche déjà ouverte masque la liste : on garde la raison du premier échec.
                self._why = self._why or ("consultation expirée, rechargement sans effet" if reloads else "ligne absente de la liste")
                return False
        self._why = self._why or "ligne introuvable après tous les « Afficher la suite »"
        return False

    async def _click_marked(self, address: str) -> bool:
        """Clic normal à la souris sur la ligne marquée ; faux si la liste a changé entre-temps (la ligne n'est plus là)."""
        page = self.page
        try:
            if not await page.evaluate(MARK_LINE_JS, [address, MARK]):
                return False
            await human.click(page, page.locator(f"[{MARK}]").first, self.settings)
            return True
        except PlaywrightError as exc:
            self._why = "ligne disparue pendant le clic"
            self.bot.log(f"Scan des Errants : clic sur {address} raté — {describe_error(exc)}.", "warn")
            return False
        finally:
            try:
                await page.evaluate(CLEAR_JS, MARK)
            except PlaywrightError:
                pass  # page rechargée : la marque a disparu avec elle

    async def _wait_panel(self, row: dict) -> dict | None:
        end = time.monotonic() + PANEL_WAIT_SECONDS
        while time.monotonic() < end:
            panel = await self.page.evaluate(PANEL_JS)
            if panel and panel["address"] == row["address"] and parse_name(panel["owner"]) == row["name"]:
                return panel
            await asyncio.sleep(0.25)
        return None

    async def _back_to_sectors(self) -> None:
        """Onglet « Secteurs » : secteur et sous-zone gardés, liste ramenée à ses 25 premières lignes."""
        if self.bot.supervisor.game_blocker():  # contrôle manuel pris pendant la lecture : on ne clique plus
            return
        page = self.page
        if await page.locator("[role=dialog]:visible").count():  # une fenêtre (fiche du joueur) ouverte par erreur masquerait la liste
            await page.keyboard.press("Escape")
        tab = page.get_by_role("tab", name="Secteurs", exact=True)
        if not await tab.count():
            raise GameUiError("onglet « Secteurs » introuvable")
        await human.click(page, tab.first, self.settings, fast=True)
        await self._list_settled()

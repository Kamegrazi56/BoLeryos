"""Rapports chiffrés du sondage des Errants (GRAZI-203) : un Errant mieux protégé renvoie un rapport « Accès : 0/6 » où tout est « Données
cryptées », sans aucune ressource (vu sur Kael le 2026-12-07). Ce n'est pas une erreur de lecture : la planète est écartée et pas retentée
pendant le délai, au lieu de coûter un Drone à chaque séance.

Tests sans navigateur ni faux jeu : le JavaScript est exécuté sous Node avec un décor minimal, la logique avec une fausse page."""

import asyncio
import json
import shutil
import subprocess
from datetime import datetime

import pytest

from app import errant_probe, probe_reports, spy_clicks
from app.errant_probe import ProbeCampaign
from app.planning import TIMEZONE
from app.probe_store import DONE, ENCRYPTED, ProbeStore, pick_targets

node_only = pytest.mark.skipif(shutil.which("node") is None, reason="Node absent")
TARGET = {"name": "Vesper-Voile", "planet": "Vesper-Voile 4", "address": "K58 82 08", "faction": "noctes", "points": 1, "distance": 10.0}
NOW = datetime(2026, 12, 7, 21, 0, tzinfo=TIMEZONE)


# ------------------------------------------------------------------ le JavaScript qui lit le rapport
def _el(text: str, children: int = 0) -> dict:
    return {"text": text, "children": children}


def _run(source: str, arg, selectors: dict, everything: list[dict], opened: bool = True):
    """Exécute `source` avec un `document` minimal : `selectors` = résultat de querySelector, `everything` = éléments de la page."""
    script = f"""
const wrap = (e) => ({{ children: {{ length: e.children }}, textContent: e.text, getClientRects: () => [1], querySelector: () => null }});
const els = {json.dumps(everything)}.map(wrap);
const lines = {json.dumps(selectors.get("lines", []))};
const dialog = {{ getClientRects: () => [1], querySelectorAll: (sel) => (sel === '*' ? els : lines.map((l) => ({{
  querySelector: (k) => ({{ textContent: l[k] }}) }}))) }};
globalThis.document = {{
  querySelector: (sel) => (sel.startsWith('[role=dialog]') ? ({'dialog' if opened else 'null'}) : (sel === '.message-reader-subject' ? wrap({json.dumps(_el("Rapport de drone : Vesper-Voile 4"))}) : null)),
  querySelectorAll: (sel) => (sel === 'body *' ? els : []),
}};
const f = ({source});
console.log(JSON.stringify(f({json.dumps(arg)}) ?? null));
"""
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


CRYPTED = [_el("Rapport de drone : Vesper-Voile 4"), _el("Accès : 0/6"), _el("Ressources"), _el("Données cryptées"), _el("Défenses"), _el("Données cryptées")]
READABLE = [_el("Rapport de drone : Aelys 7"), _el("Accès : 4/6"), _el("Ressources"), _el("Données cryptées")]


@node_only
def test_the_drone_report_says_when_there_is_no_access_at_all():
    out = _run(spy_clicks.REPORT_JS, ["Fer", "Cristal", "Éther"], {}, CRYPTED)
    assert out["noAccess"] is True and out["Fer"] is None and out["Cristal"] is None  # rien à lire


@node_only
def test_a_readable_drone_report_is_not_flagged_even_if_other_parts_are_encrypted():
    lines = [{"dt": "", "dd": "147 279"}, {"dt": "", "dd": "258 008"}, {"dt": "", "dd": "27 884"}]
    out = _run(spy_clicks.REPORT_JS, ["Fer", "Cristal", "Éther"], {"lines": lines}, READABLE)
    assert out["noAccess"] is False and out["Fer"] == "147 279" and out["Éther"] == "27 884"


@node_only
def test_the_access_text_is_found_even_when_split_in_several_elements():
    split = [_el("Rapport de drone : Vesper-Voile 4"), _el("Accès : 0/6", children=2), _el("Accès :"), _el("0/6")]
    assert _run(spy_clicks.REPORT_JS, ["Fer", "Cristal", "Éther"], {}, split)["noAccess"] is True


@node_only
def test_the_mailbox_reader_gives_the_same_signal():
    assert _run(probe_reports.READER_JS, None, {}, CRYPTED)["noAccess"] is True
    assert _run(probe_reports.READER_JS, None, {}, READABLE)["noAccess"] is False


# ------------------------------------------------------------------ la décision du sondage
class _Bot:
    def __init__(self, page=None) -> None:
        self.logs: list[tuple[str, str]] = []
        self._page = page

    def log(self, message: str, level: str = "info", **_: object) -> None:
        self.logs.append((level, message))


def _campaign(raw: dict | None, monkeypatch) -> ProbeCampaign:
    monkeypatch.setattr(errant_probe, "lap", lambda *_: None)
    class Page:
        def is_closed(self) -> bool:
            return False

        async def evaluate(self, *_):
            return raw

    async def close(*_):
        return None

    camp = object.__new__(ProbeCampaign)
    camp.bot, camp.store = _Bot(Page()), ProbeStore(None)
    camp._status = {"errors": 0, "sent": 0, "skipped": 0, "probed": 0, "over": 0}
    camp._close_report = close
    return camp


def _read(camp: ProbeCampaign) -> None:
    settings = {"method": "pilier", "minimums": {"Fer": 0, "Cristal": 1_200_000, "Éther": 0}}
    asyncio.run(camp._read_drone(TARGET, settings, None))


def test_an_encrypted_report_is_set_aside_not_counted_as_an_error(monkeypatch):
    camp = _campaign({"title": "Rapport", "Fer": None, "Cristal": None, "Éther": None, "noAccess": True}, monkeypatch)
    _read(camp)
    assert camp._status["errors"] == 0 and camp._status["skipped"] == 1 and camp._status["sent"] == 0
    assert camp.store.records()[TARGET["address"]]["status"] == ENCRYPTED
    assert camp.bot.logs[-1][0] == "info" and "chiffré" in camp.bot.logs[-1][1]
    # Relevé sur Kael : la planète doit être reconnue comme déjà tentée (même moyen que le réglage), donc sortir de la liste des cibles.
    assert camp.store.records()[TARGET["address"]]["method"] == "pilier"
    assert pick_targets([TARGET], camp.store.records(), "pilier", 24, datetime.now(TIMEZONE)) == []


def test_a_report_without_resources_and_without_the_access_signal_is_still_an_error(monkeypatch):
    camp = _campaign({"title": "Rapport", "Fer": None, "Cristal": None, "Éther": None, "noAccess": False}, monkeypatch)
    _read(camp)
    assert camp._status["errors"] == 1 and camp._status["skipped"] == 0 and TARGET["address"] not in camp.store.records()
    assert camp.bot.logs[-1][0] == "warn" and "illisible" in camp.bot.logs[-1][1]


def test_a_readable_report_is_kept_as_before(monkeypatch):
    camp = _campaign({"title": "Rapport", "Fer": "10", "Cristal": "2 000 000", "Éther": "5", "noAccess": False}, monkeypatch)
    _read(camp)
    assert camp._status["sent"] == 1 and camp._status["probed"] == 1 and camp._status["over"] == 1
    assert camp.store.records()[TARGET["address"]]["status"] == DONE


def test_an_encrypted_planet_is_not_probed_again_during_the_delay_but_later_or_with_another_method():
    store = ProbeStore(None)
    store.record(TARGET["address"], TARGET, ENCRYPTED, "pilier")
    recent = store.records()
    assert pick_targets([TARGET], recent, "pilier", 24, datetime.now(TIMEZONE)) == []  # même moyen, dans le délai : on ne dépense pas un Drone
    assert pick_targets([TARGET], recent, "sonde", 24, datetime.now(TIMEZONE)) == [TARGET]  # un autre moyen peut donner un autre résultat
    assert pick_targets([TARGET], recent, "pilier", 1, datetime.now(TIMEZONE).replace(year=2027)) == [TARGET]  # le délai passé, on retente

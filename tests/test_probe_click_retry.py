"""Clic sur Drone ignoré par le jeu (GRAZI-203) : sans bandeau, rapport ni refus au bout de quelques secondes, le sondage reclique.

Tests sans navigateur et sans faux jeu : la logique est essayée avec une fausse page, et le code JavaScript qui lit l'écran est exécuté
sous Node avec un décor minimal. Relevé réel (Kael, 2026-12-07) : 1er clic ignoré, 2e accepté ; le bandeau vert « Vortex généré. Mission
d'espionnage en cours. » apparaît moins de 1,5 s après un clic accepté."""

import asyncio
import json
import shutil
import subprocess

import pytest

from app import errant_probe, spy_clicks
from app.errant_probe import CLICK_RETRIES, ProbeCampaign

TARGET = {"name": "Zarkash", "address": "D36 51 79"}
COUNTS = (0, 0)
node_only = pytest.mark.skipif(shutil.which("node") is None, reason="Node absent")


# ------------------------------------------------------------------ le code JavaScript qui lit l'écran
def _run_js(source: str, arg: list | None, leaves: list[str], dialog: bool = False, wrappers: list[str] | None = None):
    """Exécute `source` (une fonction JS) avec un `document` minimal : des éléments feuilles portant ces textes."""
    elements = [{"children": 0, "text": t} for t in leaves] + [{"children": 1, "text": t} for t in (wrappers or [])]
    script = f"""
const els = {json.dumps(elements)}.map((e) => ({{ children: {{ length: e.children }}, textContent: e.text }}));
globalThis.document = {{
  querySelectorAll: () => els,
  querySelector: () => ({'{ getClientRects: () => [1] }' if dialog else 'null'}),
}};
const f = ({source});
console.log(JSON.stringify(f({json.dumps(arg)}) ?? null));
"""
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


GREEN = "Vortex généré. Mission d'espionnage en cours."
RED = "Impossible d'atteindre la cible : les piliers de la colonie de destination sont désactivés."


@node_only
def test_nothing_on_screen_is_no_answer():
    assert _run_js(spy_clicks.WATCH_JS, [0, 0], ["Vue d'ensemble", "Zarkash [AI]"]) is None


@node_only
def test_the_green_banner_means_the_drone_left():
    assert _run_js(spy_clicks.WATCH_JS, [0, 0], [GREEN]) == {"kind": "accepted"}
    assert _run_js(spy_clicks.WATCH_JS, [0, 0], [GREEN.upper()]) == {"kind": "accepted"}


@node_only
def test_a_banner_already_there_before_the_click_is_not_an_answer():
    assert _run_js(spy_clicks.WATCH_JS, [0, 1], [GREEN]) is None
    assert _run_js(spy_clicks.WATCH_JS, [0, 1], [GREEN, GREEN]) == {"kind": "accepted"}  # un second bandeau, lui, en est une


@node_only
def test_a_refusal_gives_its_text_and_an_old_one_is_not_counted():
    assert _run_js(spy_clicks.WATCH_JS, [0, 0], [RED]) == {"kind": "refused", "text": RED}
    assert _run_js(spy_clicks.WATCH_JS, [1, 0], [RED]) is None


@node_only
def test_the_report_window_comes_first():
    assert _run_js(spy_clicks.WATCH_JS, [0, 0], [RED, GREEN], dialog=True) == {"kind": "report"}


@node_only
def test_only_a_banner_that_starts_with_the_words_counts():
    assert _run_js(spy_clicks.WATCH_JS, [0, 0], ["Aeryn-Vortex Prime", "Un vortex généré plus tôt"]) is None
    assert _run_js(spy_clicks.WATCH_JS, [0, 0], [], wrappers=[GREEN]) is None  # un conteneur n'est pas le texte lui-même


@node_only
def test_the_banners_are_counted_before_the_click():
    assert _run_js(spy_clicks.COUNT_ACCEPTED_JS, None, [GREEN, RED, "Vue d'ensemble"]) == 1
    assert _run_js(spy_clicks.COUNT_ACCEPTED_JS, None, []) == 0


# ------------------------------------------------------------------ la reprise du clic
class _Bot:
    def __init__(self) -> None:
        self.logs: list[str] = []

    def log(self, message: str, level: str = "info", **_: object) -> None:
        self.logs.append(message)


def _campaign(monkeypatch, answers: list[dict | None], rows: list[str] | None = None, outcome: dict | None = None):
    """Sondage sans navigateur : `answers` = ce que le jeu montre après chaque clic, `rows` = état de la ligne à chaque reprise."""
    monkeypatch.setattr(errant_probe, "CLICK_RETRY_PAUSE", 0)
    camp = object.__new__(ProbeCampaign)
    camp.bot, camp._status, camp._refusals = _Bot(), {"errors": 0, "sent": 0}, 0
    camp.clicks, camp.waits = 0, 0
    pending, states = list(answers), list(rows or [])

    async def watch(before, accepted_before, seconds):
        assert (before, accepted_before) == COUNTS
        return pending.pop(0)

    async def wait_row(address, label):
        camp.waits += 1
        assert (address, label) == (TARGET["address"], "Drone")
        return states.pop(0) if states else "ok"

    async def press():
        camp.clicks += 1

    async def outcome_after_banner(before):
        return outcome

    camp._watch, camp._wait_row, camp._press_marked, camp._outcome = watch, wait_row, press, outcome_after_banner
    return camp


def test_an_answer_at_the_first_try_means_no_second_click(monkeypatch):
    camp = _campaign(monkeypatch, [{"kind": "report"}])
    assert asyncio.run(camp._answer(TARGET, COUNTS)) == {"kind": "report"}
    assert camp.clicks == 0 and camp.waits == 0


def test_an_ignored_click_is_made_again_and_the_answer_is_kept(monkeypatch):
    camp = _campaign(monkeypatch, [None, {"kind": "refused", "text": RED}])
    assert asyncio.run(camp._answer(TARGET, COUNTS)) == {"kind": "refused", "text": RED}  # la planète a les piliers fermés : refus normal, pas d'erreur
    assert camp.clicks == 1
    assert any("ignoré par le jeu" in line for line in camp.bot.logs)


def test_a_click_that_stays_ignored_is_retried_a_limited_number_of_times(monkeypatch):
    camp = _campaign(monkeypatch, [None] * (CLICK_RETRIES + 1))
    assert asyncio.run(camp._answer(TARGET, COUNTS)) is None
    assert camp.clicks == CLICK_RETRIES


def test_the_green_banner_stops_any_new_click_and_waits_for_the_report(monkeypatch):
    camp = _campaign(monkeypatch, [{"kind": "accepted"}], outcome={"kind": "report"})
    assert asyncio.run(camp._answer(TARGET, COUNTS)) == {"kind": "report"}
    assert camp.clicks == 0  # le Drone est parti : un nouveau clic en enverrait un second


def test_a_drone_that_left_without_its_report_is_not_clicked_again(monkeypatch):
    camp = _campaign(monkeypatch, [{"kind": "accepted"}], outcome=None)
    assert asyncio.run(camp._answer(TARGET, COUNTS)) == {"kind": "sent"}
    assert camp.clicks == 0


def test_a_line_that_disappears_stops_the_retries(monkeypatch):
    camp = _campaign(monkeypatch, [None, None], rows=["missing"])
    assert asyncio.run(camp._answer(TARGET, COUNTS)) is None
    assert camp.clicks == 0


def test_the_error_count_follows_the_final_answer(monkeypatch):
    settings = {"method": "pilier", "minimums": {}}
    clock = type("Clock", (), {"laps": [], "lap": lambda self, *_: None})()
    monkeypatch.setattr(errant_probe, "lap", lambda *_: None)
    silent = _campaign(monkeypatch, [None] * (CLICK_RETRIES + 1))
    asyncio.run(silent._after_drone(TARGET, settings, COUNTS, clock))
    assert silent._status["errors"] == 1 and "aucune réponse" in silent.bot.logs[-1]
    gone = _campaign(monkeypatch, [{"kind": "accepted"}], outcome=None)
    asyncio.run(gone._after_drone(TARGET, settings, COUNTS, clock))
    assert gone._status["errors"] == 1 and "Drone parti" in gone.bot.logs[-1]


# ------------------------------------------------------------------ « Les plus proches d'abord » (économiser les RT)
from datetime import datetime  # noqa: E402

from app.planning import TIMEZONE  # noqa: E402
from app.probe_store import DONE, ProbeError, ProbeStore, pick_targets, validate  # noqa: E402

NOW = datetime(2026, 12, 7, 20, 0, tzinfo=TIMEZONE)
SETTINGS = {"planet": "Colonie 4", "count": 10, "method": "pilier", "minimums": {"Fer": 0, "Cristal": 1_200_000, "Éther": 0}, "delay_hours": 24,
            "factions": ["noctes", "veyrs", "haldens"]}


def _near(rank: int, distance, faction: str = "noctes") -> dict:
    return {"name": f"Errant-{rank}", "rank": rank, "faction": faction, "address": f"N{rank:02d} 10 10", "distance": distance}


def test_by_default_the_ranking_order_is_kept():
    entries = [_near(1, 3000.0), _near(2, 100.0), _near(3, 900.0)]
    assert [e["rank"] for e in pick_targets(entries, {}, "pilier", 24, NOW)] == [1, 2, 3]


def test_nearest_first_goes_from_the_closest_to_the_farthest():
    entries = [_near(1, 3000.0), _near(2, 100.0), _near(3, 900.0)]
    assert [e["rank"] for e in pick_targets(entries, {}, "pilier", 24, NOW, nearest_first=True)] == [2, 3, 1]


def test_nearest_first_keeps_the_ranking_on_equal_distances_and_puts_unknown_ones_last():
    entries = [_near(1, None), _near(2, 500.0), _near(3, 500.0), _near(4, "?"), _near(5, 10.0)]
    assert [e["rank"] for e in pick_targets(entries, {}, "pilier", 24, NOW, nearest_first=True)] == [5, 2, 3, 1, 4]


def test_nearest_first_still_skips_recent_targets_and_unchecked_factions():
    entries = [_near(1, 50.0), _near(2, 60.0, "veyrs"), _near(3, 70.0), _near(4, 80.0)]
    records = {entries[0]["address"]: {"address": entries[0]["address"], "status": DONE, "method": "pilier", "at": "2026-12-07 19:00:00"}}
    left = pick_targets(entries, records, "pilier", 24, NOW, False, ["noctes"], True)
    assert [e["rank"] for e in left] == [3, 4]  # la plus proche est déjà sondée, la 2e est d'une faction décochée


def test_the_nearest_first_choice_is_checked_and_kept_between_runs(tmp_path):
    assert validate(SETTINGS)["nearest_first"] is False  # un ancien fichier, sans ce réglage : l'ordre d'avant
    assert validate({**SETTINGS, "nearest_first": True})["nearest_first"] is True
    with pytest.raises(ProbeError, match="plus proches"):
        validate({**SETTINGS, "nearest_first": "oui"})
    ProbeStore(str(tmp_path)).replace_settings({**SETTINGS, "nearest_first": True})
    assert ProbeStore(str(tmp_path)).settings()["nearest_first"] is True


# ------------------------------------------------------------------ GRAZI-211 : diagnostic d'un clic sans réponse, arrêt après 3 silences
def _silence_js(leaves_now: list[str], before: list[str], row_text: str = "Oryei [AI] Oryei 3 · B25 78 96", disabled: bool = False,
                covered_by: str | None = None, no_button: bool = False):
    """Exécute SILENCE_JS avec un décor : textes visibles maintenant, une ligne de planète et son bouton Drone (éventuellement recouvert)."""
    script = f"""
const leaf = (t) => ({{ children: {{ length: 0 }}, textContent: t, getClientRects: () => [1] }});
const button = {{ disabled: {json.dumps(disabled)}, getAttribute: () => null, contains: (e) => e === button,
  getBoundingClientRect: () => ({{ x: 0, y: 0, width: 10, height: 10 }}) }};
const row = {{ getClientRects: () => [1], textContent: {json.dumps(row_text)}, querySelector: () => {'null' if no_button else 'button'} }};
const cover = {json.dumps(covered_by)};
globalThis.document = {{
  querySelectorAll: (q) => q === 'body *' ? {json.dumps(leaves_now)}.map(leaf) : [row],
  elementFromPoint: () => cover ? {{ getAttribute: () => null, textContent: cover, tagName: 'DIV', contains: () => false }} : button,
}};
console.log(JSON.stringify(({spy_clicks.SILENCE_JS})(["B25 78 96", "Drone", {json.dumps(before)}])));
"""
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    return json.loads(done.stdout)


@node_only
def test_a_new_game_message_is_reported_first_and_old_texts_clock_and_numbers_are_not():
    facts = _silence_js(["Vue d'ensemble", "20:34:50", "3,916 M", "Pas assez de RT pour ce Drone", "Rauk-Noyau [AI]"], ["Vue d'ensemble"])
    assert facts["news"] == ["Pas assez de RT pour ce Drone", "Rauk-Noyau [AI]"]
    assert facts["button"] == "ok" and facts["covered"] == ""


@node_only
def test_a_button_covered_by_another_element_is_named():
    facts = _silence_js([], [], covered_by="INSTALLER ALERYOS")
    assert facts["covered"] == "INSTALLER ALERYOS" and facts["button"] == "ok"


@node_only
def test_a_greyed_or_missing_button_is_told():
    assert _silence_js([], [], disabled=True)["button"] == "grisé"
    assert _silence_js([], [], no_button=True)["button"] == "absent"
    assert _silence_js([], [], row_text="Autre planète [AI] · K01 01 01")["button"] == "absent"


def test_the_silence_note_says_what_was_seen(monkeypatch):
    camp = _campaign(monkeypatch, [])

    class Page:
        async def evaluate(self, _js, _args):
            return {"news": ["Pas assez de RT"], "button": "ok", "covered": "INSTALLER ALERYOS"}

    monkeypatch.setattr(ProbeCampaign, "page", property(lambda self: Page()))
    note = asyncio.run(camp._silence_note(TARGET["address"], "Drone", ["x"]))
    assert "« Pas assez de RT »" in note and "recouvert par « INSTALLER ALERYOS »" in note


def test_the_silence_note_never_breaks_the_probe(monkeypatch):
    camp = _campaign(monkeypatch, [])  # pas de page du tout
    assert asyncio.run(camp._silence_note(TARGET["address"], "Drone", None)) == ""


def test_three_planets_in_a_row_without_any_answer_stop_the_session(monkeypatch):
    settings = {"method": "pilier", "minimums": {}}
    clock = type("Clock", (), {"laps": [], "lap": lambda self, *_: None})()
    monkeypatch.setattr(errant_probe, "lap", lambda *_: None)
    camp = _campaign(monkeypatch, [None] * (3 * (CLICK_RETRIES + 1)))
    for _ in range(errant_probe.SILENT_LIMIT - 1):
        asyncio.run(camp._after_drone(TARGET, settings, COUNTS, clock))
    with pytest.raises(errant_probe.GameUiError, match="ne répond plus aux clics sur Drone"):
        asyncio.run(camp._after_drone(TARGET, settings, COUNTS, clock))


def test_an_answer_resets_the_count_of_silent_planets(monkeypatch):
    settings = {"method": "pilier", "minimums": {}}
    clock = type("Clock", (), {"laps": [], "lap": lambda self, *_: None})()
    monkeypatch.setattr(errant_probe, "lap", lambda *_: None)
    camp = _campaign(monkeypatch, [None] * (CLICK_RETRIES + 1) + [None] * (CLICK_RETRIES + 1) + [{"kind": "accepted"}]
                     + [None] * (CLICK_RETRIES + 1) + [None] * (CLICK_RETRIES + 1), outcome={"kind": "sent"})
    for _ in range(5):
        asyncio.run(camp._after_drone(TARGET, settings, COUNTS, clock))  # 2 silences, 1 réponse, 2 silences : jamais 3 de suite
    assert camp._silent == 2

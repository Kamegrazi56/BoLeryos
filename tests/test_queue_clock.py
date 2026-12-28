"""Heure de fin de la file d'attente : calcul entre l'horloge du jeu et l'heure de fin affichée (relevés du vrai jeu, 03/12)."""

from app.queue_clock import clock_seconds, queue_end, seconds_left


def test_clock_text_is_read_with_or_without_seconds():
    assert clock_seconds("21:28:14") == 77294.0
    assert clock_seconds("21:28") == 77280.0
    assert clock_seconds("25:00:00") is None
    assert clock_seconds("bientôt") is None
    assert clock_seconds(None) is None


def test_gap_between_the_two_clocks_is_the_time_left():
    # Kael, Colonie 6 : horloge 20:14:46, fin (21:28:14), durée affichée 1h 13m
    assert seconds_left({"now": "20:14:46", "end": "21:28:14", "left": "1h 13m"}) == 4408.0
    # Laboratoire : horloge 20:13:08, fin (20:18:47), durée 5m 39s
    assert seconds_left({"now": "20:13:08", "end": "20:18:47", "left": "5m 39s"}) == 339.0


def test_a_queue_ending_after_midnight_wraps_around():
    assert seconds_left({"now": "23:50:00", "end": "00:10:00", "left": "20m 0s"}) == 1200.0


def test_a_long_queue_uses_the_remaining_duration_to_find_the_day():
    # 1 j 13 h : l'horloge seule ne dit pas qu'il reste plus d'un jour
    assert seconds_left({"now": "10:00:00", "end": "23:00:00", "left": "1j 13h"}) == 86400.0 + 13 * 3600.0
    assert seconds_left({"now": "10:00:00", "end": "23:00:00", "left": "13h 0m"}) == 13 * 3600.0


def test_no_queue_or_unreadable_clock_gives_nothing():
    assert seconds_left(None) is None
    assert seconds_left({"now": "20:14:46", "end": None, "left": None}) is None
    assert seconds_left({"now": None, "end": "21:28:14", "left": "1h 13m"}) is None
    assert queue_end({"now": "20:14:46", "end": None, "left": None}) is None


def test_queue_end_is_an_absolute_time():
    assert queue_end({"now": "20:00:00", "end": "20:05:00", "left": "5m 0s"}, now=1000.0) == 1300.0


# ------------------------------------------------------------------------------ lecture de la page
# Structure relevée sur le vrai jeu (Kael, 03/12) : une ligne « Construction · nom · Niv. · durée · (heure) », puis une ligne
# « FILE D'ATTENTE | (heure) » dans le même bloc ; l'horloge du jeu est un bouton de l'en-tête.
REAL_QUEUE_HTML = """<header><button><span>{now}</span></button></header><main><div class="mt-0.5 flex flex-col">
<div class="min-w-0 font-mono"><div class="flex items-center"><span>Construction</span><span>Synthétiseur d'Éther</span><span>Niv. 17</span>
<span>{left}</span><span class="truncate">({end})</span></div></div>
<div class="flex items-center"><div class="font-bold">FILE D’ATTENTE</div><span>|</span><div class="tabular-nums"><span>({end})</span></div></div>
</div><p>(12:00:00)</p></main>"""


def _read(html: str) -> dict:
    import os

    from playwright.sync_api import sync_playwright

    from app.queue_clock import READ_QUEUE_JS

    chromium = os.environ.get("CHROMIUM_PATH") or ("/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else None)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.set_content(html)
            return page.evaluate(READ_QUEUE_JS)
        finally:
            browser.close()


def test_the_page_reader_takes_the_construction_line_not_the_separator():
    raw = _read(REAL_QUEUE_HTML.format(now="20:14:46", left="1h 13m", end="21:28:14"))
    assert raw == {
        "now": "20:14:46", "end": "21:28:14", "left": "1h 13m",
        "building": {"name": "Synthétiseur d'Éther", "level": 17},
    }
    assert seconds_left(raw) == 4408.0


def test_the_page_reader_finds_nothing_without_a_queue():
    raw = _read("<header><button><span>20:14:46</span></button></header><main><p>En veille tactique</p><p>(12:00:00)</p></main>")
    assert raw == {"now": "20:14:46", "end": None, "left": None}
    assert seconds_left(raw) is None


def test_kael_dated_queue_crosses_midnight_or_lasts_several_days() -> None:
    raw = _read(REAL_QUEUE_HTML.format(now="18:55:50", left="12h 22m", end="29/12 07:18:31"))
    assert seconds_left(raw) == 44561
    raw = _read(REAL_QUEUE_HTML.format(now="18:55:50", left="1j 2h", end="29/12 21:48:33"))
    assert seconds_left(raw) == 96763

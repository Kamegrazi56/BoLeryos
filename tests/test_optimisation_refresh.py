"""Relevés du jeu et demande d'un seul passage depuis le panneau Optimisation."""

import time
from unittest.mock import AsyncMock

import pytest

from app.optimisation import Activity, advise
from app.optimisation_read import PlanetPrices
from app.optimisation_rules import COMPUTER, ENERGY, IRON, SCIENCE_COST, SOLAR, price
from app.planets import Interrupted
from tests.test_optimisation import colony, record
from tests.test_optimisation_pilot import ARMY, BUILD, EAST, LAB, NORTH, SOUTH, URL, order, settings


def test_colony_8_uses_current_mine_cost_then_real_unit_price(client):
    bot = client.app.state.bot
    p = colony("Colonie 8", 28)
    p.stock = {"fer": 4_500_698, "cristal": 1_261_201, "ether": 1_839_652}
    record(bot, p, colony("Laboratoire", 30))
    bot.transporter.bookings[p.name] = (IRON, 29)
    settings(client, [BUILD])
    assert client.get(URL).json()["planets"][0]["building"]["status"] == "À financer"
    mine = {"level": 28, "costs": {"fer": 4_468_000, "cristal": 1_117_000}, "duration_s": 172800}
    bot.roi.set({p.name: {IRON: mine}})
    estimated = client.get(URL).json()["planets"][0]
    assert estimated["building"]["status"] == "Finançable"
    assert estimated["army"]["id"] == "ingenieur"
    assert estimated["army"]["target"] == 108 and not estimated["army"]["measured"]
    readings = bot.optimisation.readings
    readings.at = time.time()
    prices = PlanetPrices("", cards={"ingenieur": {"costs": {"fer": 258, "cristal": 86, "ether": 86}}})
    readings.planets[p.name] = prices
    army = client.get(URL).json()["planets"][0]["army"]
    assert army["measured"] and army["target"] == 126 and army["cost"]["fer"] == 32508
    readings.at -= 86401
    assert not client.get(URL).json()["planets"][0]["army"]["measured"]
    readings.at = time.time()
    prices.coords = "X00 00 00"
    assert not client.get(URL).json()["planets"][0]["army"]["measured"]
    bot.roi.set({p.name: {IRON: {**mine, "coords": prices.coords}}})
    data = client.get(URL).json()
    assert data["estimates"] and not data["planets"][0]["building"]["measured"]


def test_lab_shortage_uses_the_displayed_price_and_keeps_the_button_disabled(game_client, game) -> None:
    client, bot = game_client, game_client.app.state.bot
    key = "technologie-hyperespace"
    client.portal.call(bot._page.set_content, """
        <main><article><span>Niveau 9</span><h3>Technologie Hyperespace</h3><dl>
          <dt><span class="sr-only">Fer</span></dt><dd><span>1.001M</span></dd>
          <dt><span class="sr-only">Cristal</span></dt>
          <dd><span class="sr-only">Ressources insuffisantes</span><span>4.004M</span></dd>
          <dt><span class="sr-only">Éther</span></dt><dd><span>2.002M</span></dd>
          <dt>Temps de recherche</dt><dd>16 min 50 s</dd>
        </dl><button disabled>Ressources insuffisantes</button></article></main>
    """)
    cards = client.portal.call(bot.researcher._read_tab, "Civil")
    card = cards["technologie hyperespace"]
    assert card.disabled and card.level == 9 and card.duration_s == 1010
    p = colony("Colonie 2")
    p.stock = {"fer": 3_861_514, "cristal": 2_369_742, "ether": 3_356_516}
    PlanetPrices("", cards=p.cards).collect(cards, SCIENCE_COST)
    activity = Activity(minings=1, managed=frozenset({LAB}))
    levels = {key: 9, COMPUTER: 16, ENERGY: 15}
    study = advise([p], levels, activity)["research"]
    assert study["id"] == key and study["target"] == 10 and study["measured"]
    assert study["cost"] == {"fer": 1_001_000, "cristal": 4_004_000, "ether": 2_002_000}
    assert study["status"] == "À financer" and study["lacks"] == {"cristal": 1_634_258}
    p.stock["cristal"] = 4_004_000
    funded = advise([p], levels, activity)["research"]
    assert funded["id"] == key and funded["status"] == "Finançable"
    assert p.quote(key, 10) == (price(key, 10), False)
    assert not game.actions()


@pytest.mark.parametrize("field", [
    "",
    '<dd><span class="sr-only">Ressources insuffisantes</span></dd>',
    '<dd><span class="sr-only">Ressources insuffisantes</span><span>illisible</span></dd>',
])
def test_lab_does_not_borrow_a_missing_price_from_another_field(game_client, field: str) -> None:
    bot, call = game_client.app.state.bot, game_client.portal.call
    call(bot._page.set_content, f"""
        <main><article><h3>Technologie Énergie</h3><span>Niveau 15</span><dl>
          <dt>Fer</dt><dd>6.406M</dd>
          <dt>Cristal</dt>{field}
          <dt>Éther</dt><dd>6.406M</dd>
        </dl><button disabled>Ressources insuffisantes</button></article></main>
    """)
    cards = call(bot.researcher._read_tab, "Civil")
    assert cards["technologie énergie"].costs == {"Fer": 6_406_000, "Cristal": None, "Éther": 6_406_000}
    p = colony()
    PlanetPrices("", cards=p.cards).collect(cards, SCIENCE_COST)
    assert p.quote(ENERGY, 15) == (price(ENERGY, 15), False)


def test_lab_keeps_reading_prices_next_to_plain_labels(game_client) -> None:
    bot, call = game_client.app.state.bot, game_client.portal.call
    call(bot._page.set_content, """
        <main><article><h3>Technologie Énergie</h3><span>Niveau 15</span>
          <div><span>Fer</span><span>6.406M</span></div>
          <div><span>Cristal</span><span>Ressources insuffisantes</span><span>19,217 M</span></div>
          <div><span>Éther</span><span>6.406M</span></div>
        </article></main>
    """)
    cards = call(bot.researcher._read_tab, "Civil")
    assert cards["technologie énergie"].costs == {"Fer": 6_406_000, "Cristal": 19_217_000, "Éther": 6_406_000}


def test_full_read_prices_all_three_domains_without_spending(game_client, game):
    client, bot = game_client, game_client.app.state.bot
    game.reset(empire_reversed=True)
    stores = [bot.constructions, bot.researches, bot.populations]
    saved = [s.get() for s in stores]
    before = bot.scheduler.summary()
    result = client.post(URL + "/refresh")
    assert result.status_code == 200, result.text
    assert result.json()["planets"] == 3
    assert not game.actions()
    assert bot.scheduler.summary() == before
    assert saved == [s.get() for s in stores]
    readings = bot.optimisation.readings
    assert time.time() - readings.at < 5
    assert not readings.error and not readings.progress
    for name in (NORTH, EAST, SOUTH):
        cards = readings.planets[name].cards
        assert cards[IRON]["costs"] == {"fer": 201765000, "cristal": 50441000}
        assert "usine-robot" in cards and "rempart-de-fer" in cards and "pilote" in cards
        assert cards[SOLAR]["level"] == 27
        assert cards[ENERGY]["level"] == 20
        # Sur Strate, il manque du fer pour Énergie et les trois ressources pour l'ordinateur.
        assert cards[ENERGY]["costs"]["fer"] == 10_000_000
        assert cards[COMPUTER]["costs"] == {"fer": 900_000_000, "cristal": 1_600_000_000, "ether": 600_000_000}
        assert cards["ingenieur"]["costs"] == {"fer": 258, "cristal": 86, "ether": 86}
    assert len(client.get("/api/constructions").json()["roi"]["rows"]) == 9
    settings(client)
    for domain, planet, key, target in [(BUILD, NORTH, SOLAR, 28), (LAB, EAST, ENERGY, 21),
                                        (ARMY, SOUTH, "ingenieur", 7)]:
        order(client, domain, planet, key, target).raise_for_status()
    data = client.get(URL).json()
    planets = {row["name"]: row for row in data["planets"]}
    assert data["research"]["measured"] and data["research"]["cost"]["ether"] == 2_000_000
    assert planets[NORTH]["building"]["measured"] and planets[NORTH]["building"]["cost"]["fer"] == 53730000
    assert planets[SOUTH]["army"]["measured"] and planets[SOUTH]["army"]["cost"]["fer"] == 7 * 258
    assert not game.actions()


def _later(bot, domains=(BUILD,)) -> None:
    bot.scheduler._on = True
    for domain in domains:
        bot.scheduler._runtime[domain].next_at = bot.scheduler._clock() + 1800


def test_forced_pass_refreshes_then_only_wakes_pilot_once(game_client, game):
    client, bot = game_client, game_client.app.state.bot
    game.set_prod(2, "Mineur", queue=14)
    bot.scheduler.update(LAB, {"enabled": True, "min_minutes": 5, "max_minutes": 6})
    bot.optimisation.save(enabled=True, domains=[BUILD, ARMY], suspended=[ARMY], fleet=False)
    _later(bot, (BUILD, LAB))
    separate = bot.scheduler._runtime[LAB].next_at
    body = {"revision": bot.optimisation.policy.revision}
    result = client.post(URL + "/run", json=body)
    assert result.status_code == 200, result.text
    assert result.json() == {"requested": [BUILD]}
    assert client.post(URL + "/run", json=body).status_code == 409
    assert not game.actions() and bot.scheduler.pending(BUILD)
    assert bot.scheduler._runtime[LAB].next_at == separate
    assert not bot.scheduler.pending(ARMY)
    data = client.get(URL).json()
    assert next(r["army"]["status"] for r in data["planets"] if r["name"] == SOUTH) == "Formation en cours"
    assert client.portal.call(bot.scheduler.step)
    assert not client.portal.call(bot.scheduler.step)
    assert bot.scheduler._runtime[BUILD].last_ok and not bot.scheduler.pending(BUILD)
    assert game.actions() and all(a["kind"] == "building" for a in game.actions())
    assert len({a["planet"] for a in game.actions()}) == len(game.actions())


def test_force_keeps_other_timers_and_reuses_fresh_prices(client, monkeypatch):
    bot = client.app.state.bot
    settings(client, [LAB, ARMY])
    _later(bot, (LAB, ARMY))
    bot.optimisation.readings.at = time.time()
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    scan = AsyncMock()
    monkeypatch.setattr(bot.supervisor, "scan_locked", scan)
    answer = client.post(URL + "/run", json={"revision": bot.optimisation.policy.revision})
    assert answer.status_code == 200
    assert set(answer.json()["requested"]) == {LAB, ARMY}
    assert bot.scheduler.pending(LAB) and bot.scheduler.pending(ARMY)
    assert not bot.scheduler.pending(BUILD)
    scan.assert_not_awaited()


@pytest.mark.parametrize("reason", ["off", "disabled", "manual", "suspended", "busy", "revision", "planning", "lost"])
def test_run_rejects_unsafe_requests(client, monkeypatch, reason):
    bot = client.app.state.bot
    if reason != "disabled":
        bot.optimisation.save(enabled=True, domains=[BUILD], suspended=[BUILD] if reason == "suspended" else [])
    _later(bot)
    bot.scheduler._on = reason != "off"
    if reason != "lost":
        monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: "contrôle manuel" if reason == "manual" else None)
    if reason == "busy":
        monkeypatch.setattr(bot.work, "locked", lambda: True)
    if reason == "planning":
        bot.planning.replace({"enabled": True, "days": {}})
    before = bot.scheduler._runtime[BUILD].next_at
    revision = bot.optimisation.policy.revision
    response = client.post(URL + "/run", json={"revision": revision + int(reason == "revision")})
    assert response.status_code == 409, response.text
    assert bot.scheduler._runtime[BUILD].next_at == before
    assert bot.optimisation.policy.revision == revision
    if reason in ("manual", "busy", "lost"):
        assert client.post(URL + "/refresh").status_code == 409


def test_refuse_external_requests_and_recheck_after_read(client, monkeypatch):
    bot = client.app.state.bot
    revision = settings(client, [BUILD])["revision"]
    _later(bot)
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    for route in ("/refresh", "/run"):
        response = client.post(URL + route, headers={"origin": "http://ailleurs.invalid"}, json={"revision": revision})
        assert response.status_code == 403

    async def disable(instance):
        instance.optimisation.save(enabled=False, domains=[])
        return 3

    monkeypatch.setattr("app.optimisation_routes.refresh", disable)
    assert client.post(URL + "/run", json={"revision": revision}).status_code == 409
    assert not bot.scheduler.pending(BUILD)


def test_interrupted_read_keeps_prices_and_does_not_schedule(client, monkeypatch):
    bot = client.app.state.bot
    revision = settings(client, [BUILD])["revision"]
    _later(bot)
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    monkeypatch.setattr(bot.supervisor, "scan_locked", AsyncMock(side_effect=Interrupted("détail confidentiel")))
    previous = time.time() - 1500
    bot.optimisation.readings.at = previous
    answer = client.post(URL + "/run", json={"revision": revision})
    assert answer.status_code == 409 and "confidentiel" not in answer.text
    assert not bot.scheduler.pending(BUILD)
    data = client.get(URL).json()
    assert not data["reading"] and data["cards_at"] == previous
    assert "Relecture interrompue" in " ".join(data["warnings"])


@pytest.mark.parametrize("issue", ["missing", "duplicate", "mismatch", "unreadable"])
def test_incomplete_refresh_keeps_the_previous_prices_and_no_wakeup(client, monkeypatch, issue):
    bot = client.app.state.bot
    revision = settings(client, [BUILD])["revision"]
    _later(bot)
    record(bot, colony(NORTH), colony(SOUTH))
    bot.roi.set({NORTH: {IRON: {"level": 29, "costs": {"fer": 300, "cristal": 200}}}})
    previous = bot.roi.get()
    rows = bot.inventory.get()["planets"]
    if issue == "missing":
        rows.pop()
    if issue == "duplicate":
        rows[1] = rows[0]
    if issue == "mismatch":
        rows[0]["coords"] = "X00 00 00"

    async def collect(instance, name, prices):
        if issue != "unreadable":
            prices.cards[IRON] = {"level": 29, "costs": {"fer": 250, "cristal": 150}}

    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    monkeypatch.setattr(bot.supervisor, "scan_locked", AsyncMock(return_value=bot.supervisor.scan_summary()))
    monkeypatch.setattr("app.optimisation_read._buildings", collect)
    monkeypatch.setattr("app.optimisation_read._research", AsyncMock(return_value=None))
    monkeypatch.setattr("app.optimisation_read._population", AsyncMock(return_value=None))
    monkeypatch.setattr(bot.inventory_reader, "update", AsyncMock(return_value=rows))
    assert client.post(URL + "/run", json={"revision": revision}).status_code == 409
    assert not bot.scheduler.pending(BUILD) and bot.roi.get() == previous
    assert not bot.optimisation.readings.at and not bot.optimisation.readings.progress

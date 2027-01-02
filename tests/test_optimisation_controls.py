"""Utilisation du pilotage depuis Réglages, sur le faux jeu."""

import time
from unittest.mock import AsyncMock

from app.planets import GameUiError
from tests.test_optimisation import TECH, colony, record
from tests.test_optimisation_pilot import BUILD, EAST, NORTH, SOUTH
from tests.test_ui_pages import ui  # noqa: F401


def test_two_switches_per_planet_filter_focus_and_priority_forms(ui, game) -> None:
    page, errors, app = ui
    bot = app.state.bot
    record(bot, colony(NORTH), colony(EAST), colony(SOUTH))
    bot.builder._note(NORTH, end=time.time() + 3600)
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-planets .op-progress time")
    assert page.locator("#op-planets input").count() == 6
    assert not page.locator("#op-planets input:checked").count()
    build = page.get_by_role("checkbox", name="Construction automatique sur " + NORTH)
    recruit = page.get_by_role("checkbox", name="Population automatique sur " + SOUTH)
    page.select_option("#op-filter", NORTH)
    build.press("Space")
    page.wait_for_selector("#op-constructions:text('1 planète sur 3')")
    assert build.is_checked() and build.evaluate("e => e === document.activeElement")
    assert page.input_value("#op-filter") == NORTH
    assert page.locator("#op-planets input").count() == 2
    page.select_option("#op-filter", "")
    recruit.check()
    page.wait_for_selector("#op-populations:text('1 planète sur 3')")
    assert bot.optimisation.policy.planet_selection == {BUILD: [NORTH], "populations": [SOUTH]}
    page.reload()
    page.wait_for_selector("#op-planets input:checked")
    assert build.is_checked() and recruit.is_checked()
    assert page.locator("#op-planets input:checked").count() == 2
    assert not page.is_checked("#op-enabled-researches")
    for width in (1320, 960, 375, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.locator("#panel-optimisation").evaluate("p => p.scrollWidth <= p.clientWidth + 1")
    page.click("#op-priority summary")
    assert page.locator("#op-world option").all_text_contents() == [NORTH]
    page.select_option("#op-domain", "populations")
    assert page.locator("#op-world option").all_text_contents() == [SOUTH]
    page.click("#tab-constructions")
    page.click("#cons-once summary")
    page.wait_for_selector("#cons-world")
    assert page.locator("#cons-world option").all_text_contents() == [NORTH]
    assert not game.actions() and not errors


def test_row_switch_recovers_from_refusal_and_respects_suspension(ui, game) -> None:
    page, errors, app = ui
    bot = app.state.bot
    record(bot, colony(NORTH), colony(EAST))
    bot.optimisation.save(enabled=True, domains=[BUILD, "populations"], suspended=["populations"])
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-planets input:checked")
    assert page.locator('#op-planets input[name="populations"]:disabled').count() == 2
    path = "**/optimisation/planets/constructions"
    page.route(path, lambda route: route.fulfill(status=503, json={"detail": "Enregistrement impossible."}), times=1)
    build = page.get_by_role("checkbox", name="Construction automatique sur " + EAST)
    build.click()
    page.wait_for_selector("#op-feedback:text('Enregistrement impossible')")
    assert build.is_checked() and bot.optimisation.active(BUILD, EAST)
    build.uncheck()
    page.wait_for_selector("#op-constructions:text('1 planète sur 2')")
    assert not build.is_checked() and bot.optimisation.active(BUILD, NORTH)
    assert bot.optimisation.policy.suspended == ["populations"]
    assert not game.actions() and not errors


def test_force_uses_saved_planets_even_when_filtered_out(ui, game) -> None:
    page, errors, app = ui
    bot = app.state.bot
    record(bot, colony(NORTH), colony(EAST), colony(SOUTH))
    page.goto(page.base + "/reglages#optimisation")
    page.get_by_role("checkbox", name="Construction automatique sur " + NORTH).check()
    page.wait_for_selector("#op-constructions:text('1 planète sur 3')")
    page.get_by_role("checkbox", name="Population automatique sur " + SOUTH).check()
    page.wait_for_selector("#op-populations:text('1 planète sur 3')")
    for domain in (BUILD, "populations"):
        bot.scheduler._runtime[domain].next_at = bot.scheduler._clock() + 1800
    page.select_option("#op-filter", EAST)
    page.click("#power")
    page.wait_for_selector("#op-run:enabled")
    page.click("#op-run")
    assert NORTH in page.dialogs[-1] and SOUTH in page.dialogs[-1] and EAST not in page.dialogs[-1]
    page.wait_for_selector("#op-action:text('Passage demandé')", timeout=45000)
    page.wait_for_selector("#op-run:enabled", timeout=45000)
    assert [(a["planet"], a["kind"]) for a in game.actions()] == [(NORTH, "building"), (SOUTH, "production")]
    assert not errors


def test_two_live_timers_next_actions_and_persistent_lab(ui, game) -> None:
    page, errors, app = ui
    bot, p = app.state.bot, colony(NORTH)
    record(bot, p, colony(EAST))
    rows = bot.inventory.get()["planets"]
    mine = next(row for row in rows if row["name"] == NORTH)
    mine["queue_ends"] = {"building": time.time() + 97_200, "unit": time.time() + 3540}
    mine["jobs"] = {
        "building": [{"id": "mine-de-fer", "until": mine["queue_ends"]["building"]}],
        "unit": [{"id": "mineur", "target": 3000, "until": mine["queue_ends"]["unit"]}],
    }
    bot.inventory.set(rows, "manuel", TECH)
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-planets .op-progress time")
    page.select_option("#op-filter", NORTH)
    article = page.locator("#op-planets article")
    assert "Construction en cours" in article.inner_text() and "Formation en cours" in article.inner_text()
    assert "Mine de Fer · niv. 30" in article.inner_text()
    assert "1 j" in article.locator("time").first.inner_text()
    assert "3 000 Mineurs" in article.inner_text().replace(" ", " ")
    assert article.locator(".op-next").count() == 2
    old = article.locator("time").last.inner_text()
    page.wait_for_function("old => document.querySelectorAll('#op-planets time')[1].textContent !== old", arg=old)
    page.select_option("#op-lab-planet", EAST)
    page.wait_for_selector("#op-feedback:text('enregistrée')")
    page.wait_for_selector("#op-research .op-site:text('Egide')")
    assert bot.optimisation.policy.research_planet == EAST
    assert not bot.optimisation.policy.enabled
    page.reload()
    page.wait_for_function("name => document.querySelector('#op-lab-planet')?.value === name", arg=EAST)
    page.check("#op-enabled-researches")
    page.wait_for_selector("#op-researches.op-live")
    page.click("#op-priority summary")
    assert page.is_disabled("#op-world") and page.input_value("#op-world") == EAST
    page.click("#op-priority summary")
    for width in (1320, 375, 320):
        page.set_viewport_size({"width": width, "height": 940})
        assert page.locator("#panel-optimisation").evaluate("p => p.scrollWidth <= p.clientWidth + 1")
    assert not game.actions() and not errors


def test_force_next_to_refresh_confirms_only_active_domains_and_prevents_double_click(ui, game):
    page, errors, app = ui
    bot = app.state.bot
    bot.optimisation.save(enabled=True, domains=[BUILD, "populations"], suspended=["populations"])
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-scan:enabled")
    assert page.is_disabled("#op-run")
    bot.scheduler._runtime[BUILD].next_at = bot.scheduler._clock() + 1800
    page.click("#power")
    page.wait_for_selector("#op-run:enabled")
    page.click("#op-scan")
    page.wait_for_selector("#op-run-help:text('planète')", timeout=30000)
    assert page.is_disabled("#op-run") and page.is_disabled("#op-scan")
    page.wait_for_selector("#op-action:text('Relevé actualisé')", timeout=45000)
    page.wait_for_selector("#op-run:enabled")
    before = bot.optimisation.readings.at
    plan = page.request.get(page.base + "/api/optimisation").json()
    expected = {p["name"]: p["building"] for p in plan["planets"] if p["building"]["status"] == "Finançable"}
    assert before and expected and not game.actions()
    for width in (1400, 960, 375, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.locator("#panel-optimisation").evaluate("p => p.scrollWidth <= p.clientWidth + 1")
        scan, run = [page.locator("#op-" + button).bounding_box() for button in ("scan", "run")]
        assert scan["x"] < run["x"] and scan["y"] == run["y"]
    requests = []
    page.on("request", lambda r: requests.append(r.url) if r.method == "POST" else None)
    page.accept_dialogs = False
    page.click("#op-run")
    assert "Constructions" in page.dialogs[-1] and "Population" not in page.dialogs[-1]
    assert not bot.scheduler.pending(BUILD) and not requests
    page.accept_dialogs = True
    page.locator("#op-run").press("Enter")
    page.wait_for_selector("#op-action:text('Passage demandé')")
    assert page.is_disabled("#op-run")
    page.wait_for_selector("#op-run:enabled", timeout=45000)
    assert len(requests) == 1 and requests[0].endswith("/api/optimisation/run")
    assert bot.scheduler._runtime[BUILD].last_ok and bot.optimisation.readings.at == before
    sent = game.actions()
    assert len(sent) == len(expected) and all(a["kind"] == "building" for a in sent)
    assert {a["planet"]: (a["name"], a["level_after"]) for a in sent} == {
        planet: (choice["label"], choice["target"]) for planet, choice in expected.items()
    }
    assert not errors


def test_pilot_reports_a_failed_read_until_the_next_complete_pass(ui, game, monkeypatch) -> None:
    page, errors, app = ui
    bot = app.state.bot
    bot.optimisation.save(enabled=True, domains=[BUILD], fleet=False)
    for planet in (NORTH, EAST, SOUTH):
        bot.builder._note(planet, end=time.time() + 3600)
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-constructions.op-live")
    with monkeypatch.context() as patch:
        patch.setattr(bot.engine, "scan_planets", AsyncMock(side_effect=GameUiError("maintenance")))
        page.click("#power")
        page.wait_for_selector('[data-dot="optimisation"].err[title="À vérifier"]')
        warning = page.inner_text("#op-pass-error")
        assert "Constructions" in warning and "relevé des planètes indisponible" in warning
        assert page.is_checked("#op-enabled-constructions")
        assert page.locator('[data-dot="constructions"].off').count() == 1
        page.set_viewport_size({"width": 375, "height": 850})
        assert page.locator("#panel-optimisation").evaluate("p => p.scrollWidth <= p.clientWidth + 1")
    bot.scheduler.wake(BUILD)
    page.wait_for_selector("#op-pass-error", state="hidden")
    assert page.locator('[data-dot="optimisation"].on').count() == 1
    assert bot.scheduler._runtime[BUILD].last_ok and not game.actions() and not errors


def test_choose_one_or_more_domains_directly_from_optimisation(ui, game) -> None:
    page, errors, app = ui
    bot = app.state.bot
    page.goto(page.base + "/reglages#optimisation")
    page.click("#op-scan")
    page.wait_for_selector("#op-planets article", timeout=45000)
    assert page.locator("#op-domains .toggle input").count() == 3
    page.click("#op-options summary")
    page.fill("#op-interval", "37")
    page.uncheck("#op-fleet")
    page.click("#op-options summary")

    def switch(domain: str, enabled: bool, expected: list[str]) -> None:
        with page.expect_response(f"**/optimisation/domains/{domain}") as response:
            page.set_checked("#op-enabled-" + domain, enabled)
        assert response.value.ok
        page.wait_for_function(
            """names => !document.querySelector('#op-pilot').inert &&
            JSON.stringify(Array.from(document.querySelector('#op-domain').options, o => o.value))
              === JSON.stringify(names)""", arg=expected)
        assert bot.optimisation.policy.domains == expected
        assert page.is_checked("#op-enabled") == bool(expected)
        assert page.is_visible("#op-priority") == bool(expected)
        for key in ("constructions", "researches", "populations"):
            assert page.is_checked("#op-enabled-" + key) == (key in expected)
            assert not bot.scheduler.store.get(key)["enabled"]

    switch("populations", True, ["populations"])
    switch("constructions", True, ["constructions", "populations"])
    switch("populations", False, ["constructions"])
    assert bot.optimisation.policy.interval_minutes == 10 and bot.optimisation.policy.fleet
    assert page.input_value("#op-interval") == "37" and not page.is_checked("#op-fleet")
    page.reload()
    page.wait_for_selector("#op-constructions.op-live")
    switch("researches", True, ["constructions", "researches"])
    switch("constructions", False, ["researches"])
    switch("researches", False, [])
    page.wait_for_selector('[data-dot="optimisation"].off')
    assert not errors and not game.actions()


def test_one_switch_does_not_resume_a_suspension_or_another_list(ui, game) -> None:
    page, errors, app = ui
    bot = app.state.bot
    bot.optimisation.save(enabled=True, domains=["populations"], suspended=["populations"], fleet=False)
    for domain in ("constructions", "researches"):
        bot.scheduler.update(domain, {"enabled": True, "min_minutes": 5, "max_minutes": 12})
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-populations:text('Suspendue')")
    page.locator("#op-enabled-constructions").press("Space")
    page.wait_for_selector("#op-constructions.op-live")
    assert page.evaluate("document.activeElement.id") == "op-enabled-constructions"
    assert not bot.scheduler.store.get("constructions")["enabled"]
    assert page.inner_text("#op-researches") == "Fonction séparée"
    assert bot.scheduler.store.get("researches")["enabled"]
    assert not page.is_checked("#op-enabled-populations")
    assert page.inner_text("#op-populations") == "Suspendue"
    page.check("#op-enabled-populations")
    page.wait_for_selector("#op-populations.op-live")
    assert not bot.optimisation.policy.suspended and not bot.optimisation.policy.fleet
    page.click('#op-domains a[href="#constructions"]')
    page.check('[data-feature-head="constructions"] .toggle input')
    page.wait_for_selector('[data-dot="constructions"].on')
    page.click("#tab-optimisation")
    page.wait_for_selector("#op-constructions:text('Fonction séparée')")
    assert not page.is_checked("#op-enabled-constructions")
    assert page.is_checked("#op-enabled-populations") and not page.is_checked("#op-enabled-researches")
    assert not errors and not game.actions()


def test_optimisation_controls_are_scoped_reversible_and_responsive(ui, game):
    page, errors, app = ui
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-pilot")
    assert not page.is_checked("#op-enabled")
    page.click("#op-scan")
    page.wait_for_function("document.querySelectorAll('#op-planets article').length === 3", timeout=45000)
    page.check("#op-enabled")
    page.wait_for_selector("#op-priority")
    assert not page.locator('#op-pilot input[type="time"], #op-domains select, #op-apply').count()
    assert page.locator("#op-domains .op-live").count() == 3
    page.click("#op-priority summary")
    page.select_option("#op-world", "6-79-Egide")
    page.select_option("#op-item", "hangar-de-fer")
    for width in (1320, 960, 375, 320):
        page.set_viewport_size({"width": width, "height": 850})
        assert page.locator("#panel-optimisation").evaluate("p => p.scrollWidth <= p.clientWidth + 1")
    page.click("#op-add")
    page.wait_for_selector("#op-orders :text('Hangar de Fer')")
    assert app.state.bot.optimisation.priorities()["6-79-Egide"].target == 17
    page.reload()
    page.wait_for_selector("#op-orders button")
    assert page.is_checked("#op-enabled")
    assert page.inner_text("#op-populations") == "Activée"
    page.click("#op-orders button")
    page.wait_for_selector("#op-orders button", state="detached")
    page.uncheck("#op-enabled")
    page.wait_for_selector("#op-mode-state:text('Conseils seuls')")
    assert not app.state.bot.optimisation.policy.enabled
    assert game.actions() == [] and errors == []


def test_standalone_disabled_with_shared_planning_and_one_off_order(ui, game):
    page, errors, app = ui
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-pilot")
    page.click("#op-scan")
    page.wait_for_selector("#op-planets article", timeout=45000)
    assert page.inner_text("#op-constructions") == "Désactivée"
    page.click("#op-options summary")
    page.fill("#op-interval", "13")
    page.fill("#op-trips", "3")
    page.click("#op-save-options")
    page.wait_for_selector("#op-feedback:text('Réglages enregistrés')")
    bot = app.state.bot
    assert not bot.optimisation.policy.enabled
    page.check("#op-enabled")
    page.wait_for_selector("#op-constructions:text('Activée')")
    policy = bot.optimisation.policy
    assert policy.enabled and policy.interval_minutes == 13
    assert policy.max_trips == 3 and policy.fleet and not bot.scheduler.store.get("constructions")["enabled"]
    page.click("#tab-constructions")
    page.click("#cons-once summary")
    page.select_option("#cons-world", "6-79-Egide")
    page.select_option("#cons-building", "hangar-de-fer")
    page.set_viewport_size({"width": 320, "height": 850})
    assert page.locator("#cons-once").evaluate("p => p.scrollWidth <= p.clientWidth + 1")
    page.click("#cons-priority button")
    page.wait_for_selector("#cons-priority-note:text('Priorité enregistrée')")
    assert bot.optimisation.priorities()["6-79-Egide"].target == 17
    assert not bot.constructions.get()["queue"]
    assert not errors and not game.actions()


def test_automatic_and_separate_switches_from_both_pages(ui, game):
    page, errors, app = ui
    bot = app.state.bot
    bot.scheduler.update("constructions", {"enabled": True, "min_minutes": 5, "max_minutes": 12})
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-constructions:text('Fonction séparée')")
    page.check("#op-enabled")
    page.wait_for_selector('[data-dot="optimisation"].on')
    assert not bot.scheduler.store.get("constructions")["enabled"]
    page.click("#tab-constructions")
    head = '[data-feature-head="constructions"]'
    page.wait_for_selector(head + " .fhead-status:text('Gérée par Optimisation')")
    assert not page.is_checked(head + " .toggle input")
    assert page.locator(head + " .t-m").first.input_value() == "5"
    page.check(head + " .toggle input")
    page.wait_for_selector('[data-dot="constructions"].on')
    page.click("#tab-features")
    page.check('[data-feature="populations"] .toggle input')
    page.wait_for_selector('[data-dot="populations"].on')
    page.click("#tab-optimisation")
    page.wait_for_selector("#op-populations:text('Fonction séparée')")
    assert page.is_checked("#op-enabled")
    assert page.inner_text("#op-researches") == "Activée"
    assert page.inner_text("#op-constructions") == "Fonction séparée"
    assert not page.is_visible("#op-feedback")
    assert bot.optimisation.policy.domains == ["researches"]
    page.click("#op-resume")
    page.wait_for_selector("#op-resume", state="hidden")
    assert page.locator("#op-domains .op-live").count() == 3
    assert all(not bot.scheduler.store.get(d)["enabled"] for d in bot.optimisation.policy.domains)
    assert not errors and not game.actions()


def test_suspension_visible_until_explicit_reactivation(ui, game):
    page, errors, app = ui
    bot = app.state.bot
    bot.optimisation.save(enabled=True, domains=["constructions"], suspended=["constructions"], fleet=False)
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-mode-state:text('Pilotage suspendu')")
    assert not page.is_checked("#op-enabled") and not page.is_visible("#op-priority")
    page.click("#op-options summary")
    page.fill("#op-interval", "20")
    page.click("#op-save-options")
    page.wait_for_selector("#op-feedback:text('Réglages enregistrés')")
    assert not bot.optimisation.active("constructions")
    assert page.is_disabled("#op-trips")
    page.check("#op-enabled")
    page.wait_for_selector("#op-constructions:text('Activée')")
    assert not bot.optimisation.policy.fleet and bot.optimisation.policy.interval_minutes == 20
    assert not errors and not game.actions()

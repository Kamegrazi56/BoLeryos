"""Utilisation du pilotage depuis Réglages, sur le faux jeu."""

from tests.test_ui_pages import ui  # noqa: F401


def test_optimisation_controls_are_scoped_reversible_and_responsive(ui, game):
    page, errors, app = ui
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-pilot")
    assert not page.is_checked("#op-enabled")
    page.click("#op-scan")
    page.wait_for_function("document.querySelectorAll('#op-planets article').length === 3", timeout=25000)
    page.check("#op-enabled")
    assert page.is_disabled("#op-apply")
    page.select_option("#op-constructions", "auto")
    page.click("#op-apply")
    page.wait_for_selector("#op-priority")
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
    assert page.input_value("#op-populations") == "list"
    page.click("#op-orders button")
    page.wait_for_selector("#op-orders button", state="detached")
    page.uncheck("#op-enabled")
    page.click("#op-apply")
    page.wait_for_selector("#op-mode-state:text('Conseils seuls')")
    assert not app.state.bot.optimisation.policy.enabled
    assert game.actions() == [] and errors == []


def test_standalone_disabled_with_own_schedule_and_one_off_order(ui, game):
    page, errors, app = ui
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-pilot")
    page.click("#op-scan")
    page.wait_for_selector("#op-planets article", timeout=25000)
    assert "Fonctionnalité séparée" in page.inner_text("#op-constructions")
    page.check("#op-enabled")
    page.select_option("#op-constructions", "auto")
    page.fill("#op-start", "22:15")
    page.fill("#op-end", "06:30")
    page.fill("#op-interval", "13")
    page.fill("#op-trips", "3")
    page.click("#op-apply")
    page.wait_for_selector("#op-feedback:text('Pilotage enregistré')")
    bot = app.state.bot
    policy = bot.optimisation.policy
    assert policy.enabled and policy.interval_minutes == 13 and policy.start == "22:15" and policy.end == "06:30"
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

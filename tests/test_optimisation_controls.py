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
    assert page.inner_text("#op-populations") == "Optimisation"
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
    page.wait_for_selector("#op-planets article", timeout=25000)
    assert page.inner_text("#op-constructions") == "Désactivée"
    page.click("#op-options summary")
    page.fill("#op-interval", "13")
    page.fill("#op-trips", "3")
    page.click("#op-save-options")
    page.wait_for_selector("#op-feedback:text('Réglages enregistrés')")
    bot = app.state.bot
    assert not bot.optimisation.policy.enabled
    page.check("#op-enabled")
    page.wait_for_selector("#op-constructions:text('Optimisation')")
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
    assert page.inner_text("#op-researches") == "Optimisation"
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
    page.wait_for_selector("#op-constructions:text('Optimisation')")
    assert not bot.optimisation.policy.fleet and bot.optimisation.policy.interval_minutes == 20
    assert not errors and not game.actions()

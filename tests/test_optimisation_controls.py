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

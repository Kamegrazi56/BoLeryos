"""Recyclage des attaques groupées dans le faux jeu."""

from tests.test_ui_pages import ui  # noqa: F401


def test_combat_group_program_and_cancel(ui, game) -> None:
    page, errors, app = ui
    page.request.post(page.base + "/api/planets/scan")
    game.set_foundry(ops=[{"target": name, "address": "K10 20 30", "in_s": delay, "resolving": resolving}
                          for name, delay, resolving in [("Fonderie de Test", 300, False), ("Orion", 500, False),
                                                         ("Passée", -60, False), ("En cours", 100, True)]])
    page.goto(page.base + "/reglages#combat")
    page.click("#cmb-group-scan")
    page.wait_for_function("document.querySelector('#cmb-group').options.length === 2", timeout=20000)
    assert "Orion" in page.text_content("#cmb-group")
    page.select_option("#cmb-group", index=1)
    page.select_option("#cmb-source", value="Z25 95 16")
    page.click("#cmb-program")
    page.wait_for_selector("#cmb-rows tr", timeout=5000)
    row = page.inner_text("#cmb-rows")
    assert "Attaque groupée" in row and "Concorde" in row and "K10 20 30" in row
    page.click("#cmb-cancel")
    page.wait_for_function("document.querySelector('#cmb-rows').innerText.includes('annulé par vous')", timeout=5000)
    assert not errors


def test_group_schedule_keeps_time_of_actual_observation() -> None:
    from app.combat_groups import group_choices, schedule_group

    card = {"title": "Attaque groupée", "target": "Orion", "address": "K10 20 30", "countdown": "05:00"}
    choices = group_choices([card], 1000)
    [job] = schedule_group([], choices, choices[0]["id"], "Concorde", 30, 1200)
    assert job["seen_at"] == 1000 and job["depart_at"] == 1330

"""Réglages, onglets hors Opérations : sous-titres et explications dans des info-bulles « i », plus en clair (GRAZI-281)."""

from tests.test_ops_help_bubbles import MEASURE
from tests.test_ui_pages import ui  # noqa: F401  (fixture : application réelle + navigateur)

OTHER_PANELS = ["account", "features", "planning", "discord", "constructions", "researches", "populations", "ships", "components", "devices", "ruins", "foundry", "quests", "alliance"]


def test_every_other_settings_panel_explains_itself_in_info_bubbles(ui):  # noqa: F811
    page, errors, _ = ui
    for name in OTHER_PANELS:
        page.goto(f"{page.base}/reglages#{name}")
        panel = page.locator(f"#panel-{name}")
        assert panel.is_visible(), name
        assert panel.locator("details.help-box").count() == 0, name  # plus de bloc « Comment ça marche ? »
        assert panel.locator(".lede").count() == 0, name  # le sous-titre est dans la bulle du titre
        bubble = panel.locator(".panel-head .help-wide").first
        text = bubble.get_attribute("data-help") or ""
        assert len(text) > 60 and "<" not in text, name
        assert bubble.get_attribute("aria-label") == text, name
    assert errors == []


def test_these_bubbles_stay_inside_their_panel_at_four_widths(ui):  # noqa: F811
    page, errors, _ = ui
    for width in (1400, 1000, 700, 400):
        page.set_viewport_size({"width": width, "height": 900})
        for name in OTHER_PANELS:
            page.goto(f"{page.base}/reglages#{name}")
            bubbles = page.locator(f"#panel-{name} .help-wide")
            for i in range(bubbles.count()):
                bubbles.nth(i).evaluate("e => e.scrollIntoView({block: 'center'})")  # au centre : hors de la barre d'action collante du bas
                bubbles.nth(i).focus()  # le focus ouvre la même bulle que le survol
                box = page.evaluate(MEASURE, [f"#panel-{name}", i])
                assert box["content"] > 20, (name, width, i)
                assert box["width"] <= box["panelRight"] - box["panelLeft"], (name, width, i, box)
                assert box["left"] >= box["panelLeft"] - 1 and box["left"] + box["width"] <= box["panelRight"] + 1, (name, width, i, box)
    assert errors == []

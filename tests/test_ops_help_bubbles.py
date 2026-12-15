"""Réglages › Opérations : les textes explicatifs sont dans des info-bulles « i », plus en clair dans la page (GRAZI-281)."""

from tests.test_ui_pages import ui  # noqa: F401  (fixture : application réelle + navigateur)

MEASURE = """([p, i]) => {
  const bubble = document.querySelectorAll(p + ' .help-wide')[i];
  const s = getComputedStyle(bubble, '::after');
  const panel = document.querySelector(p).getBoundingClientRect();
  // la bulle est alignée à gauche de son bloc (position: absolute, left: 0) : on la situe par son ancêtre positionné
  const anchor = bubble.offsetParent ? bubble.offsetParent.getBoundingClientRect() : panel;
  return {width: parseFloat(s.width), left: anchor.left, panelLeft: panel.left, panelRight: panel.right, content: s.content.length};
}"""
OPS_PANELS = ["slots", "explorations", "excavations", "hackings", "minings", "pillars", "fleets", "errants", "combat"]


def test_each_operations_panel_explains_itself_in_an_info_bubble(ui):  # noqa: F811
    page, errors, _ = ui
    for name in OPS_PANELS:
        page.goto(f"{page.base}/reglages#{name}")
        panel = page.locator(f"#panel-{name}")
        assert panel.is_visible()
        assert panel.locator("details.help-box").count() == 0, name  # plus de bloc « Comment ça marche ? » déplié en clair
        bubble = panel.locator(".panel-head .help-wide").first
        text = bubble.get_attribute("data-help") or ""
        assert len(text) > 100 and "<" not in text, name  # texte complet, sans balise
        assert bubble.get_attribute("aria-label") == text  # lu aussi par les lecteurs d'écran


def test_the_info_icon_is_a_circled_i_and_its_bubble_stays_inside_the_panel(ui):  # noqa: F811
    page, errors, _ = ui
    css = page.request.get(page.base + "/static/icons.css").text()
    assert '.help { --icon: url("/static/icons/info.svg"); }' in css
    for width in (1400, 1000, 700, 400):
        page.set_viewport_size({"width": width, "height": 900})
        for name in OPS_PANELS:
            page.goto(f"{page.base}/reglages#{name}")
            panel = page.locator(f"#panel-{name}")
            bubble = panel.locator(".help-wide")
            for i in range(bubble.count()):  # titre du panneau, sous-titres et lignes de réglage
                bubble.nth(i).scroll_into_view_if_needed()
                bubble.nth(i).hover()
                box = page.evaluate(MEASURE, [f"#panel-{name}", i])
                assert box["content"] > 20, (name, width, i)
                assert box["width"] <= box["panelRight"] - box["panelLeft"], (name, width, i, box)
                assert box["left"] >= box["panelLeft"] - 1 and box["left"] + box["width"] <= box["panelRight"] + 1, (name, width, i, box)
    assert errors == []

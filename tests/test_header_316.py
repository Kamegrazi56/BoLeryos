"""Contrôle du bandeau commun avec le sélecteur d’instance visible."""
from tests.test_ui_pages import PAGES, ui  # noqa: F401


def test_header_with_instance_and_connection(ui):  # noqa: F811
    page, errors, _ = ui
    summary = page.request.get(page.base + "/api/instances").json()
    summary["instances"][0]["name"] = "Kael"
    summary["instances"].append(dict(summary["instances"][0], id="autre", name="Autre"))
    page.route("**/api/instances", lambda route: route.fulfill(json=summary))
    for path in PAGES:
        page.goto(page.base + path)
        page.wait_for_selector("#instance-select")
        page.wait_for_function("document.querySelector('#badge').textContent === 'Connecté'", timeout=8000)
        page.evaluate("document.fonts.ready")
        svg = page.locator('link[rel=icon][type="image/svg+xml"]').get_attribute("href")
        assert svg in page.locator(".brand-mark").evaluate("e => getComputedStyle(e).backgroundImage")
        assert page.request.get(page.base + svg).ok
        for width in (1847, 1478, 1366, 1280, 1024, 390):
            page.set_viewport_size({"width": width, "height": 850})
            metrics = page.locator("header.top").evaluate("""bar => {
                const mid = e => e.getBoundingClientRect().top + e.offsetHeight / 2;
                const badge = document.querySelector('#badge');
                return [bar.scrollWidth - bar.clientWidth, badge.getBoundingClientRect().right,
                  ...Array.from(bar.children).filter(e=>e.offsetWidth).map(e=>mid(e)-mid(badge))];
            }""")
            if width >= 1280:
                assert metrics[0] == 0, (path, width)
            assert metrics[1] <= width
            assert all(abs(offset) < 2 for offset in metrics[2:])
        assert page.get_by_role("link", name="Outils", exact=True).first.is_visible()
    assert errors == []

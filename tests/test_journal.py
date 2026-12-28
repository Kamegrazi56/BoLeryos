"""Journal dépliable sur le faux jeu."""

from collections import Counter

from app.fleet_funding import Offer
from app.funding_diagnostics import refusal
from tests.test_ui_pages import ui  # noqa: F401


def _blocked() -> dict:
    data = {"target": "Colonie 5", "purpose": "Caserne niveau 14", "maximum": 25, "state": "blocked",
            "excluded": {"Colonie 6": "chantier en cours", "Colonie 8": "aucun transporteur disponible",
                         "K64-Ker": "Synthétiseur d’Éther introuvable", "Colonie 7": "Caserne introuvable"}}
    offers = {"Colonie 2": Offer(Counter(Fer=59866000, Cristal=11690000), Counter(), 10934315),
              "Colonie 4": Offer(Counter(Fer=1205000, Cristal=991506), Counter(), 2690779)}
    refusal(offers, {k: v.stocks for k, v in offers.items()}, {"Fer": 7474972, "Cristal": 7483120}, 7, details=data)
    return data


def test_journal_preserves_open_transport(ui) -> None:
    page, errors, app = ui
    bot = app.state.bot
    bot.log("Refus détaillé <img src=x>", "warn", True, feature="constructions", transport=_blocked())
    page.goto(page.base + "/suivi")
    assert page.title() == "BoLeryos | Journal"
    assert page.inner_text('nav a[href="/suivi"]') == "Journal"
    page.select_option("#log-feature", "constructions")
    row = page.locator(".journal-entry.warn").first
    row.locator("summary").first.click()
    assert "1 332 998" in row.inner_text().replace("\u202f", " ").replace("\xa0", " ")
    assert row.locator(".journal-donors li").count() == 6
    assert "7 sur 25" in row.inner_text()
    row.locator(".journal-source summary").click()
    assert "<img src=x>" in row.inner_text() and row.locator("img").count() == 0
    bot.log("Transport confirmé", event=True, kind="launch", feature="constructions",
            transport={"target": "Colonie 8", "purpose": "Caserne niveau 14", "method": "FLEET",
                       "origin": "Colonie 2", "state": "sent", "cargo": {"Fer": 1234}})
    page.wait_for_selector(".journal-entry.ok", timeout=6000)
    assert "En route" in page.locator(".journal-entry").first.inner_text()
    assert row.locator(".journal-original").is_visible()
    page.select_option("#log-level", "warn")
    assert page.locator(".journal-entry.ok").count() == 0
    assert row.locator(".journal-original").is_visible()
    for width in (1280, 1050, 900, 390, 320):
        page.set_viewport_size({"width": width, "height": 850})
        assert page.locator("#log").evaluate("box => box.scrollWidth <= box.clientWidth")
        assert page.locator("#panel-log").bounding_box()["width"] <= width
    assert not errors


def test_partial_transport_and_reading_position(ui) -> None:
    page, errors, app = ui
    bot = app.state.bot
    bot.log("Expédition partielle", event=True, feature="constructions",
            transport={**_blocked(), "state": "partial", "remaining": {"Fer": 7474972, "Cristal": 7483120}})
    for n in range(20):
        bot.log(f"Exploration {n}", event=True, feature="explorations")
    page.set_viewport_size({"width": 1300, "height": 900})
    page.goto(page.base + "/suivi")
    row = page.locator(".journal-entry.warn").first
    row.wait_for()
    assert page.locator("#log").evaluate("""box => {
        const bottom = box.getBoundingClientRect().bottom;
        return [...box.children].filter(line => line.getBoundingClientRect().bottom <= bottom).length;
    }""") >= 16
    row.locator("summary").first.click()
    assert "Transport partiel" in row.inner_text() and "NaN" not in row.inner_text()
    row.locator(".donor-stocks summary").first.click()
    assert "Réservé" in row.inner_text()
    anchor = page.locator(".journal-preview").filter(has_text="Exploration 14")
    anchor.evaluate("node => node.closest('.log-line').scrollIntoView({block: 'start'})")
    assert anchor.evaluate("""node => {
        const box = node.closest('#log');
        return box.scrollTop > 0 && node.getBoundingClientRect().top >= box.getBoundingClientRect().top;
    }""")
    top = anchor.bounding_box()["y"]
    bot.log("Nouvelle ligne", event=True, feature="explorations")
    page.get_by_text("Nouvelle ligne", exact=True).first.wait_for(timeout=6000)
    assert abs(anchor.bounding_box()["y"] - top) < 2
    assert row.locator(".donor-stocks[open]").count() == 1
    page.select_option("#log-level", "warn")
    assert row.is_visible()
    assert not errors


def test_journal_alerts_and_storage(ui) -> None:
    page, errors, app = ui
    log = app.state.bot.log
    msg = ("Construction non lancée, aucun transport : Institut de Formation niveau 12 sur Colonie 9 — "
           "Fer : capacité 508 800 pour un coût de 560 627 (Hangar de Fer à améliorer) ; "
           "Cristal : capacité 339 200 pour un coût de 373 751 (Hangar de Cristal à améliorer).")
    log(msg, "warn", True, kind="attention", feature="constructions")
    log("Connexion : session expirée. Reconnectez-vous.", "error", True)
    log("Réponse inconnue <img src=x>", event=True, kind="failure")
    log("Débit non confirmé", event=True, kind="attention")
    page.goto(page.base + "/suivi")
    row = page.locator(".journal-entry").filter(has_text="Stockage insuffisant").first
    row.locator("summary").first.click()
    preview = row.locator(".journal-preview").inner_text().replace("\xa0", " ")
    assert "51 827" in preview and "34 551" in preview
    assert row.locator("tbody tr").count() == 2
    assert "Hangar de Cristal" in row.inner_text()
    row.locator(".journal-source summary").click()
    assert row.locator(".journal-original").text_content() == msg
    for width in (1300, 390, 320):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.locator("#log").evaluate("box => box.scrollWidth <= box.clientWidth")
    for title, count in (("Connexion", 2), ("Réponse inconnue", 1), ("Débit non confirmé", 1)):
        alert = page.locator(".journal-entry").filter(has_text=title).first
        alert.locator("summary").first.click()
        assert alert.locator(".journal-notes li").count() == count
        assert alert.locator("img").count() == 0
    page.select_option("#log-level", "warn")
    assert page.get_by_text("Débit non confirmé", exact=True).first.is_visible()
    assert row.is_visible()
    page.select_option("#log-level", "error")
    assert page.locator(".journal-entry.warn").count() == 0
    assert page.locator(".journal-entry.err").filter(has_text="Réponse inconnue").count() == 1
    assert page.locator(".journal-entry.err").filter(has_text="session expirée").count() == 1
    assert not errors

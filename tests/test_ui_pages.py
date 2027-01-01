"""Les pages de navigation dans un vrai navigateur."""

import re
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

from app.main import create_app
from tests.conftest import _free_port

PAGES = ["/", "/ecran", "/reglages", "/suivi", "/outils"]


@pytest.fixture
def ui(settings, game):
    """Application réelle servie en HTTP, avec un bot « connecté » sur le faux jeu, et un navigateur."""
    from dataclasses import replace

    from app.bot import State

    app = create_app(replace(settings, login_url=game.url + "/game/asterion/buildings"))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    bot = app.state.bot
    base = f"http://127.0.0.1:{port}"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=settings.chromium_path, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.base = base
        errors = []
        dialogs = []

        def on_dialog(d):
            dialogs.append(d.message)
            d.accept() if page.accept_dialogs else d.dismiss()

        page.on("dialog", on_dialog)
        page.dialogs = dialogs
        page.accept_dialogs = True
        # Comme un utilisateur : l'ouverture de la page Écran démarre le navigateur du bot (dans la boucle du serveur).
        page.goto(base + "/ecran")
        for _ in range(300):
            if bot._page is not None and "/game/" in bot._page.url:
                break
            time.sleep(0.1)
        bot._set(State.LOGGED_IN, "test")
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base + "/reglages")
        page.wait_for_selector("#acct-status")
        yield page, errors, app
        browser.close()
    server.should_exit = True
    thread.join(timeout=5)


def _saved(app):
    return app.state.bot.supervisor.prefs.get()


def _wait_saved(page):
    page.wait_for_function("document.querySelector('#save-msg').textContent.includes('Enregistré')", timeout=5000)


def _edit(page, action):
    """Fait une saisie puis attend que le nouvel enregistrement soit terminé."""
    action()
    page.wait_for_function("document.querySelector('#save-msg').textContent.includes('en cours') || document.querySelector('#save-msg').textContent.includes('Enregistr')", timeout=3000)
    _wait_saved(page)


# ------------------------------------------------------------------------------ navigation
def test_every_page_has_the_same_navigation_and_the_general_bot_switch(ui):
    page, errors, _ = ui
    icon_path = "/static/icons/wrench.svg"
    assert page.request.get(page.base + icon_path).ok
    for path in PAGES:
        page.goto(page.base + path)
        assert [t.strip().lower() for t in page.locator("header.top nav a").all_inner_texts()] == ["accueil", "écran", "réglages", "journal", "outils"]
        tools_link = page.locator("header.top nav").get_by_role("link", name="Outils")
        assert tools_link.evaluate("link => getComputedStyle(link, '::before').maskImage") == (
            f'url("{page.base}{icon_path}")'
        )
        assert page.locator("header.top nav a.active").count() == 1
        assert page.locator("header.top #power").text_content() == "Bot : OFF"
        assert page.locator("[data-power], #mode-chip, #mode-banner").count() == 0
        if path == "/ecran":
            assert page.evaluate("document.documentElement.scrollHeight <= innerHeight")  # aucune barre de défilement
    assert errors == []


def test_old_addresses_still_work(ui):
    page, _, _ = ui
    page.goto(page.base + "/vision")
    assert page.url.endswith("/ecran")
    page.goto(page.base + "/actions")
    assert "/reglages" in page.url
    page.goto(page.base + "/fonctionnalites")
    assert page.url.endswith("/reglages#features")
    assert page.locator("#panel-features").is_visible()


def test_the_removed_features_have_no_settings_and_no_routes(ui):
    page, _, _ = ui
    page.goto(page.base + "/reglages")
    tabs = [t.strip().lower() for t in page.locator("[role=tab]").all_inner_texts()]
    assert tabs == ["compte et univers", "fonctionnalités", "planning", "discord", "optimisation", "constructions",
                    "recherches", "population", "assemblages", "composants", "appareils spé", "places de mission",
                    "exploration", "fouilles", "piratage", "forages", "piliers", "fleet save", "flottes", "errants",
                    "recyclage de combat", "ruines", "évènement fouilles", "fonderie", "quêtes", "jetons d'alliance"]
    for tab in tabs:  # aucune section supprimée ne réapparaît, quel que soit l'onglet
        page.click(f'[role=tab]:has-text("{tab}")', strict=False)
        # titres seulement : « Expéditions simultanées » (Exploration) est un réglage, pas l'ancienne section Expéditions
        shown = [t.strip().lower() for t in page.locator("main h2:visible, main h3:visible, [role=tab]").all_inner_texts()]
        # Ce sous-titre de Recyclage de combat est distinct de l'ancienne page Attaques.
        titles = " ".join(t for t in shown if t != "attaques groupées hors fonderie")
        for word in ("expéditions", "attaques", "alertes"):
            assert word not in titles
        assert "horaires" not in shown  # l'ancienne section « Horaires » ; « Horaires du piratage » est la nouvelle
    for route in ("/api/automation", "/api/dashboard", "/api/notifications"):
        assert page.request.get(page.base + route).status == 404


# ------------------------------------------------------------------------------- réglages
def test_settings_has_no_login_form_and_never_shows_credentials(ui):
    """La connexion se fait uniquement sur l'Accueil : Réglages n'a ni champ ni bouton de connexion."""
    page, _, app = ui
    for selector in ("#acct-id", "#acct-pw", "#acct-save", "#acct-login", "#acct-forget"):
        assert page.locator(selector).count() == 0, selector
    app.state.bot.set_credentials("titulaire.secret@example.com", "mot-de-passe-tres-secret")
    page.reload()
    page.wait_for_function("document.querySelector('#acct-status').textContent.includes('en mémoire (ti***)')", timeout=5000)
    assert "titulaire.secret" not in page.content() and "mot-de-passe-tres-secret" not in page.content()
    app.state.bot.forget_credentials()
    page.reload()
    page.wait_for_function("document.querySelector('#acct-status').textContent.includes('page Accueil')", timeout=5000)


def test_settings_no_longer_offer_to_choose_the_universe(ui):
    page, _, _ = ui
    for selector in ("#universe", "#universe-list"):
        assert page.locator(selector).count() == 0, selector
    for selector in ("#login-delay-min", "#login-delay-max", "#engine", "#scan-run"):
        assert page.locator(selector).count() == 1, selector


def test_login_delay_is_saved_and_a_bad_range_is_refused(ui):
    page, _, app = ui
    _edit(page, lambda: (page.fill("#login-delay-min", "2"), page.fill("#login-delay-max", "3")))
    assert _saved(app)["login_delay"] == {"min_seconds": 2.0, "max_seconds": 3.0}
    page.fill("#login-delay-min", "9")
    page.wait_for_function("document.querySelector('#save-msg').className.includes('error')", timeout=5000)
    assert _saved(app)["login_delay"]["min_seconds"] == 2.0


def test_action_delay_is_saved_from_the_account_page(ui):
    """GRAZI-175 : la pause entre actions se règle dans Compte et univers, sans toucher au conteneur."""
    page, _, app = ui
    _edit(page, lambda: (page.fill("#action-delay-min", "0.2"), page.fill("#action-delay-max", "0.7")))
    assert _saved(app)["action_delay"] == {"min_seconds": 0.2, "max_seconds": 0.7}
    page.fill("#action-delay-min", "5")
    page.wait_for_function("document.querySelector('#save-msg').className.includes('error')", timeout=5000)
    assert _saved(app)["action_delay"]["min_seconds"] == 0.2


def test_entering_the_account_makes_the_bot_connect_by_itself(settings, game):
    """Comme TBot : identifiants saisis sur l'Accueil + univers de l'instance, et le bot se connecte tout seul."""
    from dataclasses import replace as _replace

    game.reset(require_auth=True)
    app = create_app(_replace(settings, login_url=game.url + "/", login_timeout=15.0))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=settings.chromium_path, args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.goto(f"http://127.0.0.1:{port}/reglages#account")
            page.wait_for_selector("#engine")
            # L'univers n'est plus dans les Réglages : il vient de l'instance (créée depuis l'Accueil) ; ici, par la même route.
            assert page.request.put(f"http://127.0.0.1:{port}/api/preferences", data={"universe": "Asterion"}).ok
            # La connexion se fait depuis l'Accueil : ici on enregistre les identifiants par la même route que son bouton.
            assert page.request.post(f"http://127.0.0.1:{port}/api/account/credentials", data={"identifier": "joueur.test@example.com", "password": "good-password"}).ok
            page.wait_for_function("document.querySelector('#conn-status').textContent.includes('dans la partie')", timeout=90000)
            assert "Connecté" in page.inner_text("#conn-status")
            assert "/game/" in app.state.bot._page.url and game.info()["logged_in"] is True
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_screen_page_fills_the_page_and_keeps_tools_in_a_drawer(ui):
    page, errors, _ = ui
    page.goto(page.base + "/ecran")
    assert page.locator("#screen").is_visible() and page.locator("header.top #manual").is_visible()
    header = page.locator("header.top").bounding_box()
    screen = page.locator("#screen").bounding_box()
    viewport = page.viewport_size
    assert abs(screen["y"] - (header["y"] + header["height"])) <= 2  # juste sous le bandeau
    assert screen["width"] >= viewport["width"] - 2 and abs(screen["y"] + screen["height"] - viewport["height"]) <= 2
    assert not page.locator("#log").is_visible()  # journal escamoté
    page.click("#tools-toggle")
    page.wait_for_selector("#drawer.open")
    assert page.locator("#log").is_visible() and page.locator("#rec").count() == 1
    page.click("#drawer-close")
    page.wait_for_selector("#drawer:not(.open)", state="attached")
    assert errors == []


# ---------------------------------------------------------------------------------- accueil, suivi
def test_home_shows_connection_scanned_planets_and_events(ui):
    page, errors, _ = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/")
    page.wait_for_function("document.querySelectorAll('#planets tr').length === 4", timeout=10000)
    assert "8-50-Concorde" in page.text_content("#planets")
    assert "Scan des planètes" in page.text_content("#events")
    assert page.locator("#sentence").count() == 0 and page.locator("#hero-title").count() == 0  # plus de carte « Connexion »
    assert errors == []


def test_follow_up_page_is_only_the_journal(ui):
    page, _, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/suivi")
    assert page.locator("[role=tab]").count() == 0 and page.locator("#read-state").count() == 0
    page.wait_for_function("document.querySelector('#log').textContent.includes('Scan des planètes')", timeout=10000)
    # le plus récent en haut : la dernière ligne écrite par le bot est la première affichée
    app.state.bot.log("Ligne d'essai la plus récente.", event=True)
    page.wait_for_function("document.querySelector('#log div').textContent.includes('Ligne d\\'essai la plus récente.')", timeout=5000)
    assert page.evaluate("document.getElementById('log').scrollTop") == 0
    page.check("#log-details")
    page.select_option("#log-level", "error")
    assert "Journal vide" in page.inner_text("#log") or page.locator("#log div.error").count() == page.locator("#log div").count()


def test_follow_up_journal_can_be_filtered_by_feature(ui):
    page, errors, app = ui
    app.state.bot.log("Fouilles : ligne d'essai fouilles.", event=True, feature="excavations")
    app.state.bot.log("Piratage : ligne d'essai piratage.", event=True, feature="hackings")
    app.state.bot.log("Ligne d'essai générale.", event=True)
    page.goto(page.base + "/suivi")
    page.wait_for_function("document.querySelector('#log').textContent.includes('ligne d\\'essai piratage')", timeout=10000)
    page.wait_for_function("document.querySelectorAll('#log-feature option').length > 2", timeout=5000)
    assert page.locator("#log-feature option").first.inner_text() == "Toutes"
    page.select_option("#log-feature", "excavations")
    text = page.inner_text("#log")
    assert "ligne d'essai fouilles" in text and "piratage" not in text and "générale" not in text
    page.select_option("#log-feature", "")
    assert "générale" in page.inner_text("#log")
    assert errors == []


def test_account_has_a_planet_scan_section_with_a_button_and_the_scanned_list(ui):
    page, _, _app = ui
    assert "Scan des planètes" in page.text_content("#scan-title")
    assert "Aucun scan" in page.text_content("#scan-status")
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)  # en-tête + 3 planètes
    listed = page.text_content("#scan-list")
    assert "8-50-Concorde" in listed and "Z25 95 16" in listed
    assert "3 planète(s)" in page.text_content("#scan-status") and "à la demande" in page.text_content("#scan-status")


def test_features_page_sets_the_timer_enables_reorders_and_the_switch_starts_the_bot(ui):
    page, errors, app = ui
    page.goto(page.base + "/reglages#features")
    page.evaluate("localStorage.setItem('boleryos.showTest', '1')")  # « Test » est masquée par défaut
    page.reload()
    page.wait_for_selector("[data-feature=test]")
    card = page.locator("[data-feature=test]")
    texte = card.inner_text()  # tuile compacte : l'interrupteur dit l'état, pas de texte ni de ligne « Prochain passage »
    assert not any(mot in texte for mot in ("Désactivée", "Activée", "Prochain passage", "hors planning"))
    assert card.locator(".off-planning").count() == 0 and card.locator(".pill").count() == 0
    card.get_by_label("Activer Test (ne fait rien)").check()  # sans minuteur : refusé, la case revient
    page.wait_for_function("document.querySelector('#feat-msg').className.includes('error')", timeout=5000)
    assert "minuteur" in page.inner_text("#feat-msg").lower()
    page.wait_for_function("!document.querySelector('[data-feature=test] input[type=checkbox]').checked", timeout=5000)
    page.fill("[data-feature=test] input[aria-label^='Minuteur minimum, minutes']", "0.5")  # heures laissées vides : 0
    page.fill("[data-feature=test] input[aria-label^='Minuteur maximum, minutes']", "1")
    page.wait_for_function("document.querySelector('#feat-msg').textContent.includes('Enregistré')", timeout=5000)
    page.locator("[data-feature=test]").get_by_label("Activer Test (ne fait rien)").check()
    page.wait_for_function("document.querySelector('[data-feature=test]').classList.contains('enabled')", timeout=5000)
    saved = app.state.bot.scheduler.store.get("test")
    assert (saved["enabled"], saved["min_minutes"], saved["max_minutes"]) == (True, 0.5, 1.0)
    assert page.locator("[data-feature=test] button[aria-label^='Descendre']").is_disabled()  # dernière de la liste
    page.click("#power")
    page.wait_for_function("document.querySelector('#power').textContent === 'Bot : ON'", timeout=5000)
    assert app.state.bot.scheduler.on is True
    page.click("#power")
    page.wait_for_function("document.querySelector('#power').textContent === 'Bot : OFF'", timeout=5000)
    assert errors == []


def test_the_pause_button_puts_the_bot_off_for_a_duration_and_the_power_button_cancels_it(ui):
    page, errors, app = ui
    assert page.locator("#pause-btn").is_disabled()  # bot sur OFF : rien à mettre en pause
    page.click("#power")
    page.wait_for_function("document.querySelector('#power').textContent === 'Bot : ON'", timeout=5000)
    page.wait_for_function("!document.querySelector('#pause-btn').disabled", timeout=5000)
    page.click("#pause-btn")
    assert page.locator("#pause-form").is_visible()
    page.fill("#pause-minutes", "0")
    page.click("#pause-form button[type=submit]")
    assert "720" in page.locator("#pause-msg").text_content()  # durée refusée avant tout envoi
    page.fill("#pause-minutes", "45")
    page.click("#pause-form button[type=submit]")
    page.wait_for_function("document.querySelector('#activity').textContent.startsWith('En pause')", timeout=5000)
    assert page.locator("#power").text_content() == "Bot : OFF" and not app.state.bot.scheduler.on
    assert app.state.bot.scheduler.pause.active
    page.click("#power")  # un ordre ON annule la pause
    page.wait_for_function("document.querySelector('#power').textContent === 'Bot : ON'", timeout=5000)
    assert not app.state.bot.scheduler.pause.active
    page.click("#power")
    page.wait_for_function("document.querySelector('#power').textContent === 'Bot : OFF'", timeout=5000)
    assert errors == []


def test_constructions_panel_ends_with_the_roi_section_read_from_the_cards(ui, game):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#constructions")
    page.wait_for_selector("#roi-table .empty-state")  # rien relevé : message clair, aucun chiffre inventé
    # la section est tout en bas du panneau Constructions, après le tableau des niveaux
    assert page.locator("#panel-constructions").evaluate("p => p.lastElementChild === document.getElementById('roi-table')")
    page.click("#roi-refresh")
    page.wait_for_function("document.querySelectorAll('#roi-table tbody tr').length === 9", timeout=30000)  # 3 planètes × 3 mines
    heads = page.locator("#roi-table thead th").evaluate_all("h => h.map(x => x.textContent)")
    assert heads[:3] == ["Planète", "Bâtiment", "Niveau"] and "Remboursé en" in heads
    levels = page.locator("#roi-table tbody tr td:nth-child(3)").evaluate_all("c => c.map(x => x.textContent)")
    assert all(re.fullmatch(r"(\d+) → (\d+)", t) and int(t.split(" → ")[1]) == int(t.split(" → ")[0]) + 1 for t in levels)
    assert "Coûts relevés le" in page.locator("#roi-info").inner_text()
    # bouton « Ajouter à la file » sur chaque ligne : une ligne de la liste d'objectifs, au niveau suivant, sur la bonne planète
    assert page.locator("#roi-table tbody tr button.add-queue:not([disabled])").count() == 9
    first = page.locator("#roi-table tbody tr").first
    planet, building, level = first.locator("th").text_content(), first.locator("td").nth(0).text_content(), first.locator("td").nth(1).text_content()  # text_content : le style met les titres en capitales
    target = int(level.split(" → ")[1])
    first.locator("button.add-queue").click()
    assert page.locator("#roi-table tbody tr").first.locator("button.add-queue").text_content() == f"Dans la file (niv. {target})"
    assert page.locator("#roi-table tbody tr").first.locator("button.add-queue").is_disabled()
    page.wait_for_function("document.getElementById('cons-msg').textContent === 'Enregistré.'", timeout=10000)
    saved = app.state.bot.constructions.get()["queue"]
    assert len(saved) == 1 and saved[0]["planet"] == planet and saved[0]["level"] == target
    assert page.locator(f"#cons-queue li[data-planet='{planet}'] input[type=number]").input_value() == str(target)
    assert page.locator("#roi-table tbody tr button.add-queue:not([disabled])").count() == 8  # les autres lignes restent ajoutables
    assert building in ("Mine de Fer", "Extracteur de Cristal", "Synthétiseur d'Éther")
    assert errors == []


def test_roi_never_lowers_a_goal_already_in_the_queue(ui, game):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#constructions")
    page.click("#roi-refresh")
    page.wait_for_function("document.querySelectorAll('#roi-table tbody tr').length === 9", timeout=30000)
    first = page.locator("#roi-table tbody tr").first
    planet = first.locator("th").text_content()
    mine = {"Mine de Fer": "mine-de-fer", "Extracteur de Cristal": "extracteur-de-cristal", "Synthétiseur d'Éther": "synthetiseur-d-ether"}[first.locator("td").nth(0).text_content()]
    app.state.bot.constructions.replace({"planets": [], "queue": [{"building": mine, "planet": planet, "level": 99}]})
    page.reload()  # même adresse (seule l'ancre est là) : un simple goto ne rechargerait pas la page
    page.wait_for_function("(p) => [...document.querySelectorAll('#roi-table tbody tr')].some(r => r.textContent.includes(p) && r.querySelector('button').disabled)", arg=planet, timeout=10000)
    assert "dans la file (niv. 99)" in page.locator("#roi-table").inner_text().lower()
    assert app.state.bot.constructions.get()["queue"] == [{"building": mine, "planet": planet, "level": 99}]
    assert errors == []


def test_constructions_panel_raises_targets_from_the_levels_table(ui, game):
    page, errors, app = ui
    game.reset(levels={"0": {"Caserne": 10}, "1": {"Caserne": 12}})  # niveaux différents selon la planète
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#constructions")
    assert page.locator("#cons-add, #cons-add-building, #cons-add-level").count() == 0  # plus de liste déroulante : on ne passe que par le tableau
    page.click("#cons-inv-refresh")
    page.wait_for_function("document.querySelectorAll('#cons-inv td[data-planet]').length === 16 * 3", timeout=20000)
    assert page.locator("#cons-inv button[aria-expanded]").evaluate_all("b => b.map(x => x.textContent.trim())") == ["Industrie · 8", "Infrastructures · 8"]
    # tableau affiché en entier : ni hauteur maximale ni barre de défilement
    assert page.locator("#cons-inv").evaluate("e => getComputedStyle(e).maxHeight === 'none' && e.scrollHeight <= e.clientHeight + 1 && e.scrollWidth <= e.clientWidth + 1")
    # un clic sur la ligne de catégorie masque, puis réaffiche, ses bâtiments
    page.click("#cons-inv button[aria-expanded]:has-text('Industrie')")
    assert page.locator("#cons-inv tr[data-building]").count() == 8 and page.locator("#cons-inv tr[data-building='mine-de-fer']").count() == 0
    page.click("#cons-inv td.inv-group:has-text('Industrie')")  # toute la ligne est cliquable
    assert page.locator("#cons-inv tr[data-building]").count() == 16
    # « +1 » d'une case : objectif propre à cette planète, puis un deuxième clic le monte encore (40 → 41 → 42)
    cell = "#cons-inv tr[data-building='mine-de-fer'] td[data-planet='6-79-Egide'] button.add-level"
    page.click(cell)
    page.click(cell)
    page.wait_for_function("document.querySelector('#cons-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.constructions.get()["queue"] == [{"building": "mine-de-fer", "level": 42, "planet": "6-79-Egide"}]
    assert page.text_content("#cons-inv tr[data-building='mine-de-fer'] td[data-planet='6-79-Egide'] .lv") == "40 → 42"
    # « +1 » en début de ligne : chaque planète monte de 1 niveau, depuis SON niveau
    before = page.locator("#cons-inv tr[data-building='caserne'] td[data-planet] .lv").evaluate_all("l => l.map(x => Number(x.textContent))")
    assert before[:2] == [10, 12]
    page.click("#cons-inv tr[data-building='caserne'] th button.add-level")
    page.wait_for_function("document.querySelector('#cons-msg').textContent.includes('Enregistré')", timeout=5000)
    caserne = [line for line in app.state.bot.constructions.get()["queue"] if line["building"] == "caserne"]
    assert [line["level"] for line in caserne] == [level + 1 for level in before]
    assert [line["planet"] for line in caserne] == ["8-50-Concorde", "6-79-Egide", "9-169-Strate"]
    assert page.locator("#cons-queue li[data-building]").count() == 4  # la liste montre une ligne par bâtiment et par planète
    assert page.locator("#cons-queue li[data-building] button", has_text="Supprimer").count() == 4  # le bouton garde son libellé (les flèches seules sont des icônes)
    assert page.locator("#cons-queue li[data-building] button.ic-arrow-up").count() == 4 and page.locator("#cons-queue li[data-building] button.ic-arrow-down").count() == 4
    # la liste est regroupée par planète (ordre du scan), un titre par planète, et la priorité se règle au sein de chaque planète
    assert page.locator("#cons-queue li[data-planet]").evaluate_all("l => l.map(x => x.dataset.planet)") == ["6-79-Egide", "6-79-Egide", "8-50-Concorde", "9-169-Strate"]
    assert page.locator("#cons-queue li.group-head .group-toggle").evaluate_all("h => h.map(x => x.textContent)") == ["6-79-Egide · 2", "8-50-Concorde · 1", "9-169-Strate · 1"]
    # menu déroulant par planète : un clic masque (puis réaffiche) les lignes de cette planète seulement
    page.click("#cons-queue .group-toggle:has-text('6-79-Egide')")
    assert page.locator("#cons-queue li[data-planet='6-79-Egide']").count() == 0 and page.locator("#cons-queue li[data-building]").count() == 2
    assert page.get_attribute("#cons-queue .group-toggle:has-text('6-79-Egide')", "aria-expanded") == "false"
    page.click("#cons-queue .group-toggle:has-text('6-79-Egide')")
    assert page.locator("#cons-queue li[data-building]").count() == 4
    # deux modes de lancement par planète, « dès que les ressources suffisent » par défaut ; le choix est enregistré pour cette planète
    assert page.locator("#cons-queue select.mode").evaluate_all("s => s.map(x => x.value)") == ["any", "any", "any"]
    page.select_option("#cons-queue select[aria-label='Mode de lancement : 8-50-Concorde']", "order")
    page.wait_for_function("document.querySelector('#cons-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.constructions.get()["modes"] == {"8-50-Concorde": "order"}
    assert page.locator("button[aria-label='Monter : Caserne (8-50-Concorde)']").is_disabled()  # seule ligne de sa planète
    assert page.locator("button[aria-label='Monter : Mine de Fer (6-79-Egide)']").is_disabled()  # première de sa planète
    page.click("button[aria-label='Monter : Caserne (6-79-Egide)']")
    page.wait_for_function("document.querySelector('#cons-msg').textContent.includes('Enregistré')", timeout=5000)
    first = app.state.bot.constructions.get()["queue"][0]
    assert (first["building"], first["planet"]) == ("caserne", "6-79-Egide")
    assert page.locator("#cons-queue li[data-planet='6-79-Egide']").evaluate_all("l => l.map(x => x.dataset.building)") == ["caserne", "mine-de-fer"]
    page.wait_for_function("document.querySelectorAll('#cons-planets .planet-grid input').length === 3", timeout=10000)
    assert page.is_checked("#cons-planets input[value='all']")
    page.check("#cons-planets input[value='some']")
    page.wait_for_function("document.querySelector('#cons-msg').className.includes('error')", timeout=5000)  # pas de planète cochée
    assert app.state.bot.constructions.get()["planets"] == []  # rien enregistré
    page.check("#cons-planets input[aria-label^='8-50-Concorde']")
    page.check("#cons-planets input[aria-label^='6-79-Egide']")
    page.wait_for_function("document.querySelector('#cons-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.constructions.get()["planets"] == ["6-79-Egide", "8-50-Concorde"]
    page.reload()  # réaffiché tel qu'enregistré
    page.wait_for_function("document.querySelectorAll('#cons-planets .planet-grid input:checked').length === 2", timeout=10000)
    assert page.is_checked("#cons-planets input[value='some']")
    page.click("button[aria-label='Tout cocher : les constructions']")
    page.wait_for_function("document.querySelector('#cons-msg').textContent.includes('Enregistré')", timeout=5000)
    assert len(app.state.bot.constructions.get()["planets"]) == 3
    page.click("button[aria-label='Supprimer : Mine de Fer (6-79-Egide)']")
    page.wait_for_function("document.querySelectorAll('#cons-queue li[data-building]').length === 3", timeout=5000)
    assert errors == []


def test_researches_panel_builds_an_ordered_list_with_one_research_planet(ui):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#researches")
    assert page.locator("#res-add, #res-add-research, #res-add-level").count() == 0  # plus de liste déroulante : on ne passe que par le tableau
    page.wait_for_function("document.querySelectorAll('#res-levels tr[data-research]').length === 23", timeout=5000)
    assert page.locator("#res-levels button[aria-expanded]").evaluate_all("b => b.map(x => x.textContent.trim())") == ["Civil · 11", "Militaire · 12"]
    assert page.locator("#res-levels tr[data-research='technologie-laser'] button.add-level").is_disabled()  # niveau pas encore relevé
    page.click("#res-inv-refresh")
    page.wait_for_function("document.querySelector('#res-levels tr[data-research=technologie-laser] td').textContent === '24'", timeout=20000)
    # tableau affiché en entier : ni hauteur maximale ni barre de défilement
    assert page.locator("#res-levels").evaluate("e => getComputedStyle(e).maxHeight === 'none' && e.scrollHeight <= e.clientHeight + 1 && e.scrollWidth <= e.clientWidth + 1")
    # un clic sur la ligne Civil / Militaire masque, puis réaffiche, ses recherches
    page.click("#res-levels button[aria-expanded]:has-text('Civil')")
    assert page.locator("#res-levels tr[data-research]").count() == 12
    assert page.locator("#res-levels button[aria-expanded='false']").count() == 1 and page.locator("#res-levels tr[data-research='ordinateur-quantique']").count() == 0
    page.click("#res-levels td.inv-group:has-text('Civil')")  # toute la ligne est cliquable, pas seulement le texte
    assert page.locator("#res-levels tr[data-research]").count() == 23
    page.wait_for_function("document.querySelectorAll('#res-planet option').length > 1", timeout=10000)
    page.click("#res-levels tr[data-research='technologie-laser'] button.add-level")  # niveau 24 → objectif 25
    page.wait_for_function("document.querySelector('#res-msg').className.includes('error')", timeout=5000)  # pas de planète choisie
    page.select_option("#res-planet", "6-79-Egide")
    page.click("#res-levels tr[data-research='technologie-energie'] button.add-level")  # niveau 20 → objectif 21
    page.wait_for_function("document.querySelector('#res-msg').textContent.includes('Enregistré')", timeout=5000)
    assert page.locator("#res-queue li[data-research]").evaluate_all("l => l.map(x => x.dataset.research)") == ["technologie-laser", "technologie-energie"]
    assert [line["level"] for line in app.state.bot.researches.get()["queue"]] == [25, 21]
    laser_add = page.locator("#res-levels tr[data-research='technologie-laser'] button.add-level")
    assert laser_add.is_enabled() and "niveau 26" in laser_add.get_attribute("title")  # plusieurs niveaux d'une même recherche : +1 reste actif
    laser_add.click()  # objectif 26, à la suite du 25
    page.wait_for_function("document.querySelector('#res-msg').textContent.includes('Enregistré')", timeout=5000)
    assert [line["level"] for line in app.state.bot.researches.get()["queue"]] == [25, 21, 26]
    assert "objectif 25, 26" in page.text_content("#res-levels tr[data-research='technologie-laser'] td.res-goal")
    page.click("button[aria-label='Monter : Technologie Énergie']")
    page.wait_for_function("document.querySelector('#res-msg').textContent.includes('Enregistré')", timeout=5000)
    saved = app.state.bot.researches.get()
    assert saved["planet"] == "6-79-Egide" and [line["research"] for line in saved["queue"]] == ["technologie-energie", "technologie-laser", "technologie-laser"]
    assert errors == []


def test_population_panel_buttons_create_lines_in_the_chosen_mode(ui):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#populations")
    assert page.locator("#pop-add, #pop-add-population, #pop-add-mode, #pop-add-amount").count() == 0  # plus de liste déroulante : on ne passe que par le tableau
    assert "Aucun effectif relevé" in page.text_content("#pop-inv")
    page.click("#pop-inv-refresh")
    page.wait_for_function("document.querySelectorAll('#pop-inv td[data-planet]').length === 10 * 3", timeout=20000)
    assert page.locator("#pop-inv button[aria-expanded]").evaluate_all("b => b.map(x => x.textContent.trim())") == ["Assaut · 4", "Logistique · 3", "Administration · 3"]
    # tableau affiché en entier : ni hauteur maximale ni barre de défilement
    assert page.locator("#pop-inv").evaluate("e => getComputedStyle(e).maxHeight === 'none' && e.scrollHeight <= e.clientHeight + 1 && e.scrollWidth <= e.clientWidth + 1")
    # un clic sur la ligne de catégorie masque, puis réaffiche, ses populations
    page.click("#pop-inv button[aria-expanded]:has-text('Assaut')")
    assert page.locator("#pop-inv tr[data-population]").count() == 6 and page.locator("#pop-inv tr[data-population='rempart-de-fer']").count() == 0
    page.click("#pop-inv td.inv-group:has-text('Assaut')")  # toute la ligne est cliquable
    assert page.locator("#pop-inv tr[data-population]").count() == 10
    # barre au-dessus du tableau : par défaut « Nombre à atteindre », qui ne se répète jamais
    assert page.locator("#pop-tools input[name=pop-tool-mode]").evaluate_all("r => r.map(x => [x.value, x.checked])") == [["max", False], ["fixed", False], ["target", True]]
    assert page.locator("#pop-tool-repeat").is_disabled() and page.is_visible("#pop-tool-amount")
    # « Nombre à atteindre » 12 : le bouton d'une case fixe l'objectif de CETTE planète, un deuxième clic ne change rien
    page.fill("#pop-tool-amount", "12")
    cell = "#pop-inv tr[data-population='pilote'] td[data-planet='6-79-Egide'] button.add-level"
    assert page.text_content(cell) == "→ 12"
    page.click(cell)
    page.click(cell)
    page.wait_for_function("document.querySelector('#pop-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.populations.get()["queue"] == [{"population": "pilote", "mode": "target", "amount": 12, "planets": ["6-79-Egide"], "repeat": False}]
    assert page.text_content("#pop-inv tr[data-population='pilote'] td[data-planet='6-79-Egide'] .lv") == "10 → 12"
    # le bouton en début de ligne agit sur chaque planète : 6 Mineurs partout
    page.fill("#pop-tool-amount", "6")
    page.click("#pop-inv tr[data-population='mineur'] th button.add-level")
    page.wait_for_function("document.querySelector('#pop-msg').textContent.includes('Enregistré')", timeout=5000)
    mineurs = [ln for ln in app.state.bot.populations.get()["queue"] if ln["population"] == "mineur"]
    assert [(ln["planets"][0], ln["amount"], ln["mode"], ln["repeat"]) for ln in mineurs] == [("8-50-Concorde", 6, "target", False), ("6-79-Egide", 6, "target", False), ("9-169-Strate", 6, "target", False)]
    assert page.locator("#pop-queue li[data-population]").count() == 4  # une ligne par population et par planète
    # « Quantité définie » 25, à chaque passage : la ligne de la case est REMPLACÉE, à sa place dans la liste
    page.check("#pop-tools input[value=fixed]")
    assert page.locator("#pop-tool-repeat").is_enabled() and page.is_checked("#pop-tool-repeat")  # à chaque passage par défaut
    page.fill("#pop-tool-amount", "25")
    assert page.text_content(cell) == "+25"
    page.click(cell)
    page.wait_for_function("document.querySelector('#pop-msg').textContent.includes('Enregistré')", timeout=5000)
    queue = app.state.bot.populations.get()["queue"]
    assert queue[0] == {"population": "pilote", "mode": "fixed", "amount": 25, "planets": ["6-79-Egide"], "repeat": True} and len(queue) == 4
    assert page.text_content("#pop-inv tr[data-population='pilote'] td[data-planet='6-79-Egide'] .tag") == "+25 ↻"
    # l'interrupteur « Une seule fois » s'applique aux lignes créées ensuite
    page.uncheck("#pop-tool-repeat")
    assert "Une seule fois" in page.text_content("#pop-tool-repeat-label")
    page.click(cell)
    page.wait_for_function("document.querySelector('#pop-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.populations.get()["queue"][0]["repeat"] is False
    assert page.text_content("#pop-inv tr[data-population='pilote'] td[data-planet='6-79-Egide'] .tag") == "+25 1×"
    # « Max » : pas de quantité, le bouton affiche MAX
    page.check("#pop-tools input[value=max]")
    assert page.is_hidden("#pop-tool-amount") and page.text_content(cell) == "MAX"
    strate = "#pop-inv tr[data-population='mineur'] td[data-planet='9-169-Strate'] button.add-level"
    page.click(strate)
    page.wait_for_function("document.querySelector('#pop-msg').textContent.includes('Enregistré')", timeout=5000)
    last = [ln for ln in app.state.bot.populations.get()["queue"] if ln["population"] == "mineur" and ln["planets"] == ["9-169-Strate"]]
    assert last == [{"population": "mineur", "mode": "max", "amount": 0, "planets": ["9-169-Strate"], "repeat": False}]
    # une quantité invalide désactive les boutons (sauf en mode Max)
    page.check("#pop-tools input[value=target]")
    page.fill("#pop-tool-amount", "0")
    assert page.locator("#pop-inv button.add-level:not([disabled])").count() == 0
    page.fill("#pop-tool-amount", "3")
    assert page.locator("#pop-inv button.add-level[disabled]").count() == 0
    # la liste reste modifiable : ordre, suppression
    page.click("button[aria-label='Monter : Mineur']")
    page.wait_for_function("document.querySelector('#pop-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.populations.get()["queue"][0]["population"] == "mineur"
    page.click("button[aria-label='Supprimer : Pilote']")
    page.wait_for_function("document.querySelectorAll('#pop-queue li[data-population]').length === 3", timeout=5000)
    assert errors == []


def test_population_cell_goes_above_the_target_of_an_all_planets_line(ui):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#populations")
    page.click("#pop-inv-refresh")
    page.wait_for_function("document.querySelectorAll('#pop-inv td[data-planet]').length === 10 * 3", timeout=20000)
    app.state.bot.populations.replace({"queue": [{"population": "pilote", "mode": "target", "amount": 50, "planets": [], "repeat": False}]})
    page.reload()
    page.wait_for_function("document.querySelectorAll('#pop-inv td[data-planet]').length === 10 * 3", timeout=20000)
    assert page.text_content("#pop-inv tr[data-population='pilote'] td[data-planet='8-50-Concorde'] .lv") == "10 → 50"
    page.fill("#pop-tool-amount", "51")
    page.click("#pop-inv tr[data-population='pilote'] td[data-planet='8-50-Concorde'] button.add-level")
    page.wait_for_function("document.querySelector('#pop-msg').textContent.includes('Enregistré')", timeout=5000)
    queue = app.state.bot.populations.get()["queue"]
    assert [(ln["planets"], ln["amount"]) for ln in queue] == [([], 50), (["8-50-Concorde"], 51)]  # la ligne de la planète est la plus précise
    page.reload()  # les réglages des boutons sont retenus par le navigateur
    page.wait_for_function("document.querySelectorAll('#pop-inv td[data-planet]').length === 10 * 3", timeout=20000)
    assert page.input_value("#pop-tool-amount") == "51" and page.is_checked("#pop-tools input[value=target]")
    assert errors == []


def test_pillars_panel_programs_a_change_and_explains_a_refusal(ui):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#pillars")
    page.reload()
    page.wait_for_function("document.querySelectorAll('#pil-planet option').length === 3", timeout=10000)
    assert page.input_value("#pil-at")  # date proposée : dans 2 h
    assert "Le bot cliquera le" in page.text_content("#pil-hint")
    page.select_option("#pil-planet", "6-79-Egide")
    page.check("input[name=pil-action][value=close]")
    page.click("#pil-add")
    page.wait_for_function("document.getElementById('pil-msg').classList.contains('ok')")
    (change,) = app.state.bot.pillars.pending()
    assert (change["planet"], change["action"]) == ("6-79-Egide", "close")
    assert page.locator("#pil-changes li[data-id]").count() == 1 and "Programmé" in page.text_content("#pil-changes")
    page.click("#pil-add")  # même planète, même heure : déjà fermée à ce moment-là
    page.wait_for_function("document.getElementById('pil-msg').classList.contains('error')")
    assert "déjà fermés" in page.text_content("#pil-msg")
    page.click(f"#pil-changes li[data-id='{change['id']}'] button")
    page.wait_for_function("document.querySelectorAll('#pil-changes li[data-id]').length === 0")
    assert app.state.bot.pillars.pending() == []
    assert errors == []


def test_fleets_panel_reads_the_flights_programs_a_return_and_explains_a_refusal(ui):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#fleets")
    page.reload()
    assert "Aucun relevé" in page.text_content("#flt-status-line")
    page.click("#flt-scan")
    page.wait_for_function("document.querySelectorAll('#flt-fleet option').length === 1", timeout=20000)
    assert "Déploiement" in page.text_content("#flt-fleets") and "476051 U" in page.text_content("#flt-fleets")
    page.fill("#flt-at", "2020-01-01T10:00")  # dans le passé
    page.click("#flt-add")
    page.wait_for_function("document.getElementById('flt-msg').classList.contains('error')")
    assert "déjà passée" in page.text_content("#flt-msg")
    page.fill("#flt-at", time.strftime("%Y-%m-%dT%H:%M", time.localtime(time.time() + 7 * 24 * 3600)))
    page.click("#flt-add")
    page.wait_for_function("document.getElementById('flt-msg').classList.contains('ok')")
    (recall,) = app.state.bot.fleets.pending()
    assert page.locator("#flt-recalls li[data-id]").count() == 1 and "Programmé" in page.text_content("#flt-recalls")
    page.fill("#flt-margin", "9")
    page.press("#flt-margin", "Tab")
    page.wait_for_function("document.getElementById('flt-msg').textContent.includes('Marge')", timeout=5000)
    assert app.state.bot.fleets.margin() == 9
    page.click(f"#flt-recalls li[data-id='{recall['id']}'] button")
    page.wait_for_function("document.querySelectorAll('#flt-recalls li[data-id]').length === 0")
    assert errors == []


def test_slots_panel_saves_the_places_kept_free_and_the_priority(ui):
    page, errors, app = ui
    page.goto(page.base + "/reglages#slots")
    page.wait_for_function("document.querySelectorAll('#slots-order li[data-feature]').length === 4", timeout=10000)
    assert page.locator("#slots-order li[data-feature]").evaluate_all("l => l.map(x => x.dataset.feature)") == ["excavations", "explorations", "minings", "hackings"]
    assert "désactivée : ne réserve rien" in page.text_content("#slots-order")
    page.fill("#slots-reserve", "2")
    page.wait_for_function("document.getElementById('slots-msg').textContent === 'Enregistré.'", timeout=5000)
    page.click("button[aria-label='Plus prioritaire : Piratage']")
    page.wait_for_function("document.querySelector('#slots-order li[data-feature]:nth-child(3)').dataset.feature === 'hackings'", timeout=5000)
    assert app.state.bot.slots.get() == {"reserve": 2, "order": ["excavations", "explorations", "hackings", "minings"]}
    assert "2 place(s) libre(s)" in page.text_content("#slots-summary")
    assert errors == []


def test_minings_panel_chooses_the_drills(ui):
    page, errors, app = ui
    page.goto(page.base + "/reglages#minings")
    page.wait_for_function("document.querySelectorAll('#mine-drills input').length === 2", timeout=10000)
    assert page.is_checked("input[aria-label='Engin de forage Foreuse orbitale']")
    assert not page.is_checked("input[aria-label='Engin de forage Navette de forage']")
    page.check("input[aria-label='Engin de forage Navette de forage']")
    page.uncheck("input[aria-label='Engin de forage Foreuse orbitale']")
    page.click("#mine-save")
    page.wait_for_function("document.getElementById('mine-msg').textContent === 'Enregistré.'", timeout=5000)
    assert app.state.bot.minings.get()["drills"] == ["navette"]
    page.uncheck("input[aria-label='Engin de forage Navette de forage']")
    page.click("#mine-save")
    page.wait_for_function("document.getElementById('mine-msg').textContent.includes('Engins de forage')", timeout=5000)
    assert errors == []


def test_settings_page_has_only_one_panel_at_a_time(ui):
    page, errors, _ = ui
    page.goto(page.base + "/reglages")
    # ordre du menu latéral : Bot, Économie, Opérations, Événement (ruines, Appel des profondeurs, Fonderie), Missions (quêtes), Alliance
    ids = ["account", "features", "planning", "discord", "optimisation", "constructions", "researches", "populations",
           "ships", "components", "devices", "slots", "explorations", "excavations", "hackings", "minings", "pillars",
           "fleet-save", "fleets", "errants", "combat", "ruins", "digevent", "foundry", "quests", "alliance"]
    assert page.locator("[role=tab]").count() == len(ids)
    for tab in ids:
        page.click(f"#tab-{tab}")
        assert page.get_attribute(f"#tab-{tab}", "aria-selected") == "true"
        assert [page.locator(f"#panel-{p}").is_visible() for p in ids] == [p == tab for p in ids]
        assert page.url.endswith(f"#{tab}")
    page.goto(page.base + "/reglages#constructions")
    assert page.locator("#panel-constructions").is_visible()  # un lien direct ouvre le bon onglet
    for current, following in zip(ids[3:], ids[4:] + ids[:1]):  # flèche du bas : entrée suivante, puis retour au début
        page.press(f"#tab-{current}", "ArrowDown")
        assert page.locator(f"#panel-{following}").is_visible(), following
    page.press("#tab-account", "ArrowUp")
    assert page.locator("#panel-alliance").is_visible()
    assert errors == []


def test_optimisation_live_read_only_and_responsive(ui, game):
    page, errors, app = ui
    bot = app.state.bot
    stores = [bot.constructions, bot.researches, bot.populations]
    saved = [store.get() for store in stores]
    game.reset(empire_reversed=True)
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_selector("#op-scan:enabled")
    page.click("#op-scan")
    page.wait_for_function("document.querySelectorAll('#op-planets article').length === 3", timeout=45000)
    page.wait_for_selector("#op-planets .op-choice details")
    assert page.locator("#op-research .op-choice").count() == 1
    name = page.locator("#op-planets h4").first.inner_text()
    page.select_option("#op-filter", name)
    assert page.locator("#op-planets article").count() == 1
    page.click("#op-planets .op-name summary")
    bot.builder._states[name] = {"end": time.time() + 1200, "wait": None, "loop": False}
    page.wait_for_selector("#op-planets :text('Construction en cours')", timeout=10000)
    assert page.locator("#op-filter").input_value() == name
    assert page.locator("#op-planets .op-name details[open]").count() == 1
    for width in (1320, 960, 375, 320):
        page.set_viewport_size({"width": width, "height": 820})
        assert page.locator("#panel-optimisation").evaluate("p => p.scrollWidth <= p.clientWidth + 1")
    assert saved == [store.get() for store in stores]
    assert errors == []


def test_optimisation_only_reads_the_game_after_opt_in_and_stops_when_hidden(ui):
    page, errors, _ = ui
    requests = []
    def observe(request):
        if request.method == "POST":
            requests.append(request.url)

    page.on("request", observe)
    page.goto(page.base + "/reglages#optimisation")
    page.wait_for_function("!document.getElementById('op-time').textContent.includes('Calcul')")
    assert requests == []
    page.check("#op-follow")
    page.wait_for_selector("#op-scan:enabled", timeout=45000)
    assert [url.split("/api/")[-1] for url in requests] == ["optimisation/refresh"]
    assert page.locator("#op-action").inner_text() == "Relevé actualisé pour 3 planètes."
    page.click("#tab-constructions")
    page.click("#tab-optimisation")
    assert not page.is_checked("#op-follow")
    assert len(requests) == 1 and errors == []


def _menu_ids(page):
    return page.eval_on_selector_all(".side-nav [role=tab]", "els => els.map(e => e.dataset.tab)")


def test_settings_menu_tabs_can_be_reordered_inside_their_section_and_the_order_is_kept(ui):
    page, errors, app = ui
    page.goto(page.base + "/reglages")
    before = _menu_ids(page)
    # glisser « Recherches » sous « Population » (même section Économie)
    page.drag_and_drop("#tab-researches", "#tab-populations", target_position={"x": 20, "y": 30})
    page.wait_for_function("document.getElementById('save-msg').textContent === 'Ordre du menu enregistré.'", timeout=5000)
    after = _menu_ids(page)
    assert after.index("populations") < after.index("researches")
    assert app.state.bot.supervisor.prefs.get()["menu_order"] == after
    # un onglet ne change pas de section : « Errants » (Opérations) lâché sur « Jetons d'alliance » reste en place
    page.drag_and_drop("#tab-errants", "#tab-alliance")
    assert _menu_ids(page) == after
    # Alt + flèche du haut : « Compte et univers » est déjà en tête de sa section, « Planning » monte d'un cran
    page.focus("#tab-planning")
    page.keyboard.press("Alt+ArrowUp")
    assert _menu_ids(page).index("planning") < after.index("planning")
    # l'ordre revient après rechargement ; les titres de section n'ont pas bougé
    page.reload()
    page.wait_for_function("document.querySelector('.side-nav [role=tab]').dataset.tab === 'account'", timeout=5000)
    assert _menu_ids(page) != before
    assert page.locator(".side-group").all_text_contents() == ["Bot", "Économie", "Opérations", "Événement", "Missions", "Alliance"]
    assert errors == []


def test_each_feature_page_has_its_switch_and_the_menu_shows_its_state(ui):
    page, errors, app = ui
    page.goto(page.base + "/reglages#alliance")
    head = page.locator("[data-feature-head=alliance_tokens]")
    # minuteur en heures + minutes : 2 h à 4 h 30 min, enregistré en minutes par le bot
    head.get_by_label("Minuteur minimum, heures, de Dons de jetons d'alliance (page)").fill("2")
    head.get_by_label("Minuteur maximum, heures, de Dons de jetons d'alliance (page)").fill("4")
    head.get_by_label("Minuteur maximum, minutes, de Dons de jetons d'alliance (page)").fill("30")
    page.wait_for_function("document.querySelector('#feat-msg').textContent.includes('Enregistré')", timeout=5000)
    head.get_by_label("Activer Dons de jetons d'alliance (page)").check()
    page.wait_for_selector("[data-dot=alliance].on", timeout=5000)  # pastille verte dans le menu
    saved = app.state.bot.scheduler.store.get("alliance_tokens")
    assert (saved["enabled"], saved["min_minutes"], saved["max_minutes"]) == (True, 120.0, 270.0)
    # relu : 270 minutes s'affichent « 4 h 30 min », dans la liste comme dans l'en-tête
    card = page.locator("[data-feature=alliance_tokens]")
    assert card.get_by_label("Minuteur maximum, heures, de Dons de jetons d'alliance").input_value() == "4"
    assert card.get_by_label("Minuteur maximum, minutes, de Dons de jetons d'alliance").input_value() == "30"
    page.click("#tab-features")
    assert page.locator("[data-feature=alliance_tokens]").get_by_label("Activer Dons de jetons d'alliance", exact=True).is_checked()  # même réglage dans la liste
    assert page.locator("[data-feature=test]").count() == 0  # « Test » est masquée
    assert errors == []


def test_excavation_event_tab_has_a_manual_search_and_its_settings(ui):
    """GRAZI-289 : onglet de l'évènement (groupe « Événement ») : bouton manuel de recherche, nom lu dans le jeu, réglages."""
    page, errors, app = ui
    page.goto(page.base + "/reglages#digevent")
    page.reload()
    page.click("#tab-digevent")
    page.wait_for_selector("#dig-enabled", state="visible")
    assert page.is_checked("#dig-enabled") and page.is_checked("#dig-pre") and page.input_value("#dig-margin") == "60"
    assert "Aucun évènement suivi" in page.text_content("#dig-status") and page.is_enabled("#dig-search")
    page.uncheck("#dig-enabled")
    page.wait_for_function("document.getElementById('dig-msg').textContent === 'Enregistré.'")
    page.uncheck("#dig-pre")
    page.wait_for_function("document.getElementById('dig-msg').textContent === 'Enregistré.'")
    page.fill("#dig-margin", "90")
    page.dispatch_event("#dig-margin", "change")
    page.wait_for_function("document.getElementById('dig-msg').textContent === 'Enregistré.'")
    s = app.state.bot.excavations.get()
    assert (s["event_auto"], s["event_pre"], s["event_margin_min"]) == (False, False, 90)
    app.state.bot.excavations.set_event({"id": "ev2", "title": "Échos abyssaux", "starts_at": time.time() + 3600, "ends_at": time.time() + 86400,
                                         "fetched_at": None, "goals": [], "searched_at": time.time(), "search_note": "Trouvé : « Échos abyssaux »."})
    page.wait_for_function("document.getElementById('tab-digevent').textContent === 'Échos abyssaux'", timeout=8000)
    assert "Évènement à venir" in page.text_content("#dig-status") and "Trouvé" in page.text_content("#dig-search-msg")
    assert page.locator("#panel-excavations #exc-event-auto").count() == 0
    # plan prévu (18/12) : une ligne par Fouille, objectifs avec leur date prévue
    store = app.state.bot.excavations
    store.replace({"duration": 3, "units": {"Mineur": 1}, "planets": [{"name": "P1", "copies": 3}], "mira": "P1", "delay_min": 1, "delay_max": 5})
    store.set_event_settings({"event_auto": True})
    now = time.time()
    store.set_event({"id": "ev3", "title": "L’Appel des Profondeurs", "starts_at": now + 5 * 3600, "ends_at": now + 4 * 86400, "fetched_at": None,
                     "goals": [{"family": "duration_3h", "progress": 0, "goal": 5, "left": 5, "targets": [2, 5]},
                               {"family": "duration_24h", "progress": 0, "goal": 3, "left": 3, "targets": [1, 3]},
                               {"family": "mira", "progress": 1, "goal": 4, "left": 3, "targets": [1, 2, 4]}]})
    page.wait_for_selector("#dig-plan:not([hidden])", timeout=8000)
    assert page.locator("#dig-plan-lanes .plan-lane").count() == 3 and page.locator(".plan-block[title*='veille']").count() == 3
    assert "Mira" in page.text_content("#dig-plan-lanes .plan-lane >> nth=0") and page.locator("#dig-plan-goals tr").count() == 3
    assert "Heures de Fouilles réussies prévues" in page.text_content("#dig-plan-hours")
    page.locator("#panel-digevent").screenshot(path="/tmp/gz289_sim/onglet-evenement.png")
    assert errors == []


def test_excavation_event_strategy_flow(ui):
    """GRAZI-289 (18/12 soir) : heure d'arrivée de la première vague → « Calculer la stratégie » → frise → planning."""
    page, errors, app = ui
    store = app.state.bot.excavations
    store.replace({"duration": 3, "units": {"Mineur": 1}, "planets": [{"name": "P1", "copies": 2}], "mira": "P1", "delay_min": 1, "delay_max": 5})
    now = time.time()
    store.set_event({"id": "ev4", "title": "L’Appel des Profondeurs", "starts_at": now + 2 * 86400, "ends_at": now + 5 * 86400, "fetched_at": None,
                     "goals": [{"family": "duration_6h", "progress": 0, "goal": 6, "left": 6, "targets": [3, 6]}]})
    page.goto(page.base + "/reglages#digevent")
    page.reload()
    page.click("#tab-digevent")
    page.wait_for_selector("#dig-arrival", state="visible")
    page.wait_for_function("document.getElementById('dig-strategy-state').textContent.startsWith('Aperçu')", timeout=8000)
    page.fill("#dig-arrival", "06:30")
    page.dispatch_event("#dig-arrival", "change")
    page.wait_for_function("document.getElementById('dig-arrival-msg').textContent.startsWith('Enregistré')", timeout=8000)
    assert store.get()["event_arrival"] == "06:30"
    page.click("#dig-strategy")
    page.wait_for_function("document.getElementById('dig-strategy-msg').textContent.startsWith('Stratégie calculée')", timeout=8000)
    assert store.strategy() and page.locator("#dig-plan").is_visible()
    assert page.get_by_role("heading", name="Modifier la stratégie").count() == 0
    assert "Stratégie enregistrée" in page.text_content("#dig-strategy-state")
    page.click("#dig-sched-compute")
    page.wait_for_function("document.getElementById('dig-sched-msg').textContent.startsWith('Planning calculé')", timeout=8000)
    assert store.get()["event_schedule"]["enabled"] and page.is_checked("#dig-sched-on")
    page.locator("#panel-digevent").screenshot(path="/tmp/gz289_sim/strategie.png")
    page.click("#dig-strategy-clear")
    page.wait_for_function("document.getElementById('dig-strategy-msg').textContent.startsWith('Stratégie effacée')", timeout=8000)
    assert store.strategy() is None
    assert errors == []


def test_drag_reorders_saved_excavations(ui):
    from datetime import datetime, timedelta
    from app.planning import TIMEZONE

    page, errors, app = ui
    store = app.state.bot.excavations
    tomorrow = datetime.now(TIMEZONE) + timedelta(days=1)
    start = int(tomorrow.replace(hour=8, minute=0, second=0, microsecond=0).timestamp())
    store.set_event({"id": "drag", "title": "Fouilles", "starts_at": start - 3600,
                     "ends_at": start + 3 * 86400, "goals": []})
    items = [{"start": start, "hours": 3}, {"start": start + 3 * 3600, "hours": 6}]
    store.set_strategy({"event_id": "drag", "computed_at": time.time(), "lanes": [
        {"planet": "P", "index": 0, "mira": False, "items": items},
        {"planet": "P", "index": 1, "mira": False, "items": [{"start": start, "hours": 12}]}]})
    page.goto(page.base + "/reglages#digevent")
    page.click("#tab-digevent")
    track = page.locator("#dig-plan-lanes")
    source = track.locator(".duration-3")
    target = track.locator(".duration-6")
    source.wait_for(state="visible", timeout=8000)
    page.click("#dig-edit")
    source.click(button="right")
    page.wait_for_function("!document.querySelector('.plan-block.duration-3')")
    page.click("#dig-edit-cancel")
    assert source.is_visible()
    page.click("#dig-edit")
    source.scroll_into_view_if_needed()
    a, b = source.bounding_box(), target.bounding_box()
    page.mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 2)
    page.mouse.down()
    page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=5)
    with page.expect_response("**/strategy/draft", timeout=4000) as response:
        page.mouse.up()
    assert response.value.ok, response.value.text()
    page.wait_for_function("document.querySelector('#dig-move-msg').textContent.startsWith('Modification en attente')", timeout=4000)
    assert [it["hours"] for it in store.strategy()["lanes"][0]["items"]] == [3, 6]
    page.wait_for_function(f"document.querySelector('.plan-block.duration-3').dataset.start == {start + 6 * 3600}")
    assert track.locator(".plan-block").first.inner_text() == "6 h"
    block = track.locator(".duration-6")
    box = block.bounding_box()
    with page.expect_response("**/strategy/draft") as response:
        block.click(button="right")
    assert response.value.ok
    page.wait_for_function("!document.querySelector('.plan-block.duration-6')")
    assert [it["hours"] for it in store.strategy()["lanes"][0]["items"]] == [3, 6]
    page.click("#dig-add")
    page.select_option("#dig-add-hours", "3")
    row = track.locator(".plan-track").first
    row.scroll_into_view_if_needed()
    # Le milieu du bloc retiré laisse la place à trois heures avant la fouille suivante.
    left = row.bounding_box()["x"]
    with page.expect_response("**/strategy/draft") as response:
        row.click(position={"x": box["x"] - left + box["width"] / 2, "y": 10})
    assert response.value.ok, response.value.text()
    page.wait_for_function("document.querySelectorAll('.plan-block.duration-3').length === 2")
    track.get_by_role("button", name="Fouille 1", exact=True).click()
    page.click("#dig-copy")
    assert page.locator("#dig-paste").is_disabled()
    destination = track.get_by_role("button", name="Fouille 2", exact=True)
    destination.press("Enter")
    assert destination.get_attribute("aria-pressed") == "true"
    page.click("#dig-paste")
    page.wait_for_function("document.querySelectorAll('.plan-block.duration-3').length === 4")
    assert store.strategy()["lanes"][1]["items"][0]["hours"] == 12
    page.click("#dig-edit-save")
    page.locator("#dig-edit").wait_for(state="visible")
    assert page.locator("#dig-sched-grid").is_visible()
    assert "mis à jour" in page.locator("#dig-sched-msg").inner_text()
    page.reload()
    page.wait_for_function("document.querySelectorAll('.plan-block.duration-3').length === 4")
    schedules = [[(it["start"], it["hours"], bool(it.get("launched"))) for it in lane["items"]]
                 for lane in store.strategy()["lanes"]]
    assert schedules[0] == schedules[1]
    assert [it["hours"] for it in store.strategy()["lanes"][0]["items"]] == [3, 3]
    assert not errors


def test_excavation_panel_sets_departure_planets_and_the_duration_and_team_of_each_excavation(ui):
    page, errors, app = ui
    egide, concorde = "6-79-Egide", "8-50-Concorde"
    page.click("#scan-run")  # scan des planètes (page Compte et univers), comme les autres onglets
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#excavations")
    page.reload()  # même page (seul l'onglet change) : on la recharge pour relire les planètes scannées
    page.wait_for_function("document.querySelectorAll('#exc-planets .planet-grid input').length === 3", timeout=10000)
    # envoi commun : équipe et durée
    page.fill("#exc-units input[aria-label='Quantité Scientifique']", "3000")
    page.fill("#exc-units input[aria-label='Quantité Mineur']", "2000")
    assert "Équipe : 5000 / 5000" in page.text_content("#exc-units")
    page.select_option("#exc-duration", "12")
    # planètes choisies, chacune avec ses Fouilles simultanées ; Mira avec la Fouille 1 d'Egide
    page.check("#exc-planets input[value='some']")
    page.check(f"#exc-planets input[aria-label^='{egide}']")
    page.check(f"#exc-planets input[aria-label^='{concorde}']")
    page.fill(f"input[aria-label='Fouilles simultanées : {egide}']", "2")
    page.dispatch_event(f"input[aria-label='Fouilles simultanées : {egide}']", "change")
    page.select_option("#exc-mira", egide)
    page.click("#exc-save")  # délai pas encore choisi : refusé avec un message en français
    page.wait_for_function("document.getElementById('exc-msg').classList.contains('error')")
    assert "Délai" in page.text_content("#exc-msg")
    page.fill("#exc-delay-min", "5")
    page.fill("#exc-delay-max", "15")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    s = app.state.bot.excavations.get()
    assert (s["duration"], s["units"], s["mira"], s["per_slot"], s["delay_min"], s["delay_max"]) == (12, {"Scientifique": 3000, "Mineur": 2000}, egide, False, 5, 15)
    assert [(p["name"], p["copies"]) for p in s["planets"]] == [(egide, 2), (concorde, 1)]
    # « Longue fouille pendant sommeil » (GRAZI-150) : décochée par défaut, enregistrée, relue après rechargement
    assert s["long_sleep"] is False and not page.is_checked("#exc-long-sleep")
    page.check("#exc-long-sleep")
    assert "Longue fouille pendant sommeil" in page.text_content("#exc-summary")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    assert app.state.bot.excavations.get()["long_sleep"] is True
    page.reload()
    page.click("#tab-excavations")
    page.wait_for_selector("#exc-long-sleep", state="visible")
    assert page.is_checked("#exc-long-sleep")
    page.uncheck("#exc-long-sleep")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    assert app.state.bot.excavations.get()["long_sleep"] is False
    # « Relancer ensemble » (GRAZI-254) : cochée par défaut, enregistrée ; réduction de Mira mesurée affichée quand elle est connue
    assert s["sync"] is True and page.is_checked("#exc-sync") and "Relance groupée" in page.text_content("#exc-summary")
    assert "pas encore mesurée" in page.text_content("#exc-mira-cut")
    page.uncheck("#exc-sync")
    assert "Relance groupée" not in page.text_content("#exc-summary")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    assert app.state.bot.excavations.get()["sync"] is False
    page.check("#exc-sync")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    assert app.state.bot.excavations.get()["sync"] is True
    app.state.bot.excavations.set_mira_cut(0.03)
    page.reload()
    page.click("#tab-excavations")
    page.wait_for_function("document.getElementById('exc-mira-cut').textContent.includes('3 %')")
    # vérification de secours : 30 min par défaut, délai modifiable, case décochée = désactivée, délai gardé en recochant
    assert s["recheck_min"] == 30 and page.is_checked("#exc-recheck-on") and page.input_value("#exc-recheck-min") == "30"
    page.fill("#exc-recheck-min", "90")
    page.uncheck("#exc-recheck-on")
    assert page.is_disabled("#exc-recheck-min") and "Contrôle de secours désactivé" in page.text_content("#exc-summary")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    assert app.state.bot.excavations.get()["recheck_min"] == 0
    assert app.state.bot.excavations.get()["recheck_kept_min"] == 90  # mémorisé avec les réglages
    page.reload()  # le délai choisi survit au rechargement de la page
    page.click("#tab-excavations")
    page.wait_for_selector("#exc-recheck-min", state="visible")
    assert not page.is_checked("#exc-recheck-on") and page.is_disabled("#exc-recheck-min") and page.input_value("#exc-recheck-min") == "90"
    page.check("#exc-recheck-on")
    assert page.input_value("#exc-recheck-min") == "90" and "toutes les 90 min" in page.text_content("#exc-summary")
    page.fill("#exc-recheck-min", "0")  # délai illisible avec la case cochée : refusé, jamais remplacé en silence
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').classList.contains('error')")
    assert "Vérification de secours" in page.text_content("#exc-msg") and app.state.bot.excavations.get()["recheck_min"] == 0
    page.fill("#exc-recheck-min", "90")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    assert app.state.bot.excavations.get()["recheck_min"] == 90
    # réglages différents par Fouille : chaque Fouille part de l'envoi commun, puis se modifie
    page.check("#exc-per-slot")
    where = f"{egide}, Fouille 2"
    assert page.input_value(f"select[aria-label='Durée : {where}']") == "12"
    page.select_option(f"select[aria-label='Durée : {where}']", "24")
    page.fill(f"input[aria-label='Quantité Scientifique : {where}']", "")
    page.fill(f"input[aria-label='Quantité Mineur : {where}']", "1000")
    assert "Fouille 2 : 24 h, 1000 unités" in page.text_content("#exc-summary")
    page.click("#exc-save")
    page.wait_for_function("document.getElementById('exc-msg').textContent === 'Enregistré.'")
    s = app.state.bot.excavations.get()
    assert s["per_slot"] is True
    assert s["planets"][0]["fouilles"] == [{"duration": 12, "units": {"Scientifique": 3000, "Mineur": 2000}}, {"duration": 24, "units": {"Mineur": 1000}}]
    assert errors == []


def _drag(page, scope, start, end):
    """Cliquer-glisser sur la grille de la semaine, de la case (jour, quart d'heure) `start` à `end`."""
    boxes = [page.locator(f"{scope} .wg-cell[data-d='{d}'][data-i='{i}']").bounding_box() for d, i in (start, end)]
    page.mouse.move(boxes[0]["x"] + boxes[0]["width"] / 2, boxes[0]["y"] + boxes[0]["height"] / 2)
    page.mouse.down()
    page.mouse.move(boxes[1]["x"] + boxes[1]["width"] / 2, boxes[1]["y"] + boxes[1]["height"] / 2, steps=8)
    page.mouse.up()


def test_planning_panel_paints_and_types_slots_and_saves_the_random_offset(ui):
    page, errors, app = ui
    page.goto(page.base + "/reglages#planning")
    page.wait_for_selector("#plan-days input[aria-label='Planning, lundi']")
    page.check("#plan-enabled")
    page.fill("#plan-days input[aria-label='Planning, lundi']", "7:30-11h45")  # au clavier : minutes exactes gardées
    page.press("#plan-days input[aria-label='Planning, lundi']", "Tab")
    page.fill("#plan-days input[aria-label='Planning, jeudi']", "22-2")  # passe minuit : une seule plage
    page.press("#plan-days input[aria-label='Planning, jeudi']", "Tab")
    _drag(page, "#plan-days", (1, 32), (2, 47))  # mardi 08:00 → mercredi 11:45 (dernière case) : 2 jours d'un geste
    assert page.input_value("#plan-days input[aria-label='Planning, mardi']") == "08:00-12:00"
    page.fill("#plan-offset-min", "2")
    page.fill("#plan-offset-max", "9")
    page.click("#plan-save")
    page.wait_for_function("document.getElementById('plan-msg').textContent === 'Enregistré.'")
    saved = app.state.bot.planning.get()
    assert saved["enabled"] is True and saved["offset_min"] == 2 and saved["offset_max"] == 9
    assert saved["days"]["mon"] == [{"start": "07:30", "end": "11:45"}]
    assert saved["days"]["tue"] == saved["days"]["wed"] == [{"start": "08:00", "end": "12:00"}]
    assert saved["days"]["thu"] == [{"start": "22:00", "end": "02:00"}] and saved["days"]["fri"] == []
    _drag(page, "#plan-days", (1, 40), (1, 40))  # un clic sur une case allumée l'éteint : mardi 10:00-10:15
    assert page.input_value("#plan-days input[aria-label='Planning, mardi']") == "08:00-10:00, 10:15-12:00"
    page.fill("#plan-days input[aria-label='Planning, vendredi']", "8 à midi")
    page.press("#plan-days input[aria-label='Planning, vendredi']", "Tab")
    page.click("#plan-save")
    page.wait_for_function("document.getElementById('plan-msg').textContent.startsWith('À corriger')")
    assert "non compris" in page.text_content("#plan-msg")
    assert page.text_content("#plan-status").startswith(("Dans une plage", "Hors plage"))
    assert errors == []


def test_week_grid_keeps_midnight_slots_whole(ui):
    page, errors, _ = ui
    page.goto(page.base + "/reglages#planning")
    page.wait_for_selector("#plan-days .wg-cell")
    roundtrip = "(days) => window.weekGrid.fromCells(window.weekGrid.toCells(days))"
    assert page.evaluate(roundtrip, {"tue": [{"start": "22:00", "end": "02:00"}]})["tue"] == [{"start": "22:00", "end": "02:00"}]
    sunday = page.evaluate(roundtrip, {"sun": [{"start": "23:00", "end": "01:30"}]})  # dimanche → lundi
    assert sunday["sun"] == [{"start": "23:00", "end": "01:30"}] and sunday["mon"] == []
    full = page.evaluate(roundtrip, {"wed": [{"start": "00:00", "end": "12:00"}, {"start": "12:00", "end": "00:00"}]})
    assert full["wed"] == [{"start": "00:00", "end": "12:00"}, {"start": "12:00", "end": "00:00"}]  # journée entière
    long_run = {"mon": [{"start": "20:00", "end": "00:00"}], "tue": [{"start": "00:00", "end": "12:00"}, {"start": "12:00", "end": "00:00"}],
                "wed": [{"start": "00:00", "end": "03:00"}]}
    split = page.evaluate(roundtrip, long_run)  # plus de 24 h d'affilée : coupée à minuit
    assert split["mon"] == long_run["mon"] and split["tue"] == long_run["tue"] and split["wed"] == long_run["wed"]
    assert page.evaluate("() => window.weekGrid.parse('8-10; 16h30-20, 24-1')") == [
        {"start": "00:00", "end": "01:00"}, {"start": "08:00", "end": "10:00"}, {"start": "16:30", "end": "20:00"}]
    assert errors == []


def test_hacking_hours_save_inside_the_bot_planning_and_refuse_outside(ui):
    page, errors, app = ui
    bot = app.state.bot
    bot.planning.replace({"enabled": True, "days": {"mon": [{"start": "08:00", "end": "22:00"}]}, "offset_min": 0, "offset_max": 0})
    page.goto(page.base + "/reglages#hackings")
    page.reload()  # la page était déjà chargée par la fixture : relue avec le planning du bot ci-dessus
    box = "#panel-hackings [data-feature-hours=hackings]"
    page.wait_for_selector(f"{box} input[aria-label='Limiter le piratage à des horaires']")
    page.check(f"{box} input[aria-label='Limiter le piratage à des horaires']")
    grey = f"{box} .wg-cell.blocked"
    assert page.locator(f"{box} .wg-cell[data-d='0'][data-i='90']").get_attribute("class").count("blocked") == 1  # lundi 22:30
    assert "blocked" not in page.locator(f"{box} .wg-cell[data-d='0'][data-i='40']").get_attribute("class")  # lundi 10:00
    assert page.locator(grey).count() == 96 * 7 - 56  # seul le lundi 08:00-22:00 (56 quarts d'heure) n'est pas grisé
    field = f"{box} input[aria-label='Horaires du piratage, lundi']"
    page.fill(field, "8-10, 16-20")
    page.press(field, "Tab")
    _drag(page, box, (0, 84), (0, 92))  # lundi 21:00 → 23:00 : seules les cases du planning du bot s'allument
    assert page.input_value(field) == "08:00-10:00, 16:00-20:00, 21:00-22:00"
    page.click(f"{box} button:has-text('Enregistrer les horaires')")
    page.wait_for_function(f"document.querySelector(\"{box} .msg\").textContent === 'Enregistré.'", timeout=5000)
    assert bot.feature_hours.get("hackings")["days"]["mon"] == [
        {"start": "08:00", "end": "10:00"}, {"start": "16:00", "end": "20:00"}, {"start": "21:00", "end": "22:00"}]
    page.fill(field, "8-10, 16-23")  # au clavier, on peut sortir du planning : le serveur refuse
    page.press(field, "Tab")
    page.click(f"{box} button:has-text('Enregistrer les horaires')")
    page.wait_for_function(f"document.querySelector(\"{box} .msg\").textContent.includes('sort du planning du bot')", timeout=5000)
    assert bot.feature_hours.get("hackings")["days"]["mon"][1]["end"] == "20:00"  # refusé : rien n'a changé
    assert "on" in page.locator(f"{box} .wg-cell[data-d='0'][data-i='90']").get_attribute("class")  # 22:30 en rouge (allumé + grisé)
    assert page.locator("#panel-explorations [data-feature-hours=explorations]").count() == 1
    assert errors == []


def test_ruins_panel_saves_the_choices_and_the_manual_wave_button_follows_the_switch(ui):
    page, errors, app = ui
    bot = app.state.bot
    page.goto(page.base + "/reglages#ruins")
    page.wait_for_selector("#ruin-unit")
    page.select_option("#ruin-unit", "II")
    page.select_option("#ruin-mode", "max")
    assert page.locator("#ruin-count").is_disabled()  # « Max » : le nombre n'a plus de sens
    page.select_option("#ruin-mode", "count")
    page.fill("#ruin-count", "7")
    page.fill("#ruin-margin", "90")
    page.fill("#ruin-check", "15")
    page.uncheck("#ruin-cadence-auto")
    page.fill("#ruin-cadence-min", "240")
    page.fill("#ruin-cadence-max", "300")
    page.click("#ruin-save")
    page.wait_for_function("document.querySelector('#ruin-msg').textContent === 'Enregistré.'", timeout=5000)
    assert bot.ruins.get() == {"unit": "II", "mode": "count", "count": 7, "margin_s": 90, "check_every": 15,
                               "cadence_auto": False, "cadence_min": 240, "cadence_max": 300}
    page.click("#ruin-trigger")  # fonctionnalité éteinte : refusé, rien n'est signalé
    page.wait_for_function("document.querySelector('#ruin-msg').textContent.includes('désactivé')", timeout=5000)
    assert bot.ruins.state()["pending"] is None
    bot.scheduler.update("ruins", {"enabled": True})
    page.click("#ruin-trigger")
    page.wait_for_function("document.querySelector('#ruin-msg').textContent.includes('Vague signalée')", timeout=5000)
    assert bot.ruins.state()["pending"]["source"] == "bouton"
    assert "Vague signalée à" in page.text_content("#ruin-status")
    page.fill("#ruin-count", "0")
    page.click("#ruin-save")
    page.wait_for_function("document.querySelector('#ruin-msg').className.includes('error')", timeout=5000)  # refusé par le bot
    assert errors == []


def test_foundry_panel_recognises_scans_chooses_and_programs_the_send(ui, game):
    page, errors, app = ui
    bot = app.state.bot
    assert len(page.request.post(page.base + "/api/planets/scan").json()["planets"]) == 3
    game.set_foundry(ops=[{"target": "Fonderie de FROZEN", "address": "B18 55 83", "in_s": 3000}],
                     recyclers={"6-79-Egide": {"Recycleur I": 6, "Recycleur II": 3}, "8-50-Concorde": {"Recycleur I": 4}, "9-169-Strate": {}})
    page.goto(page.base + "/reglages#foundry")
    page.wait_for_selector("#fdry-delay")
    page.fill("#fdry-delay", "45")
    page.fill("#fdry-target", "b185583")  # la cible est saisie par le joueur, à n'importe quel espacement
    page.click("#fdry-save")
    page.wait_for_function("document.querySelector('#fdry-msg').textContent === 'Enregistré.'", timeout=5000)
    assert bot.foundry_store.get() == {"delay_s": 45, "target": "B18 55 83"}
    page.fill("#fdry-target", "Fonderie")
    page.click("#fdry-save")  # refusé par le bot
    page.wait_for_function("document.querySelector('#fdry-msg').className.includes('error')", timeout=5000)
    page.fill("#fdry-target", "B18 55 83")
    page.click("#fdry-save")
    page.wait_for_function("document.querySelector('#fdry-msg').textContent === 'Enregistré.'", timeout=5000)
    assert page.locator("#fdry-arm").is_disabled()  # rien n'est reconnu : pas de programmation possible
    page.click("#fdry-recognize")
    page.wait_for_function("document.querySelector('#fdry-operation').textContent.includes('B18 55 83')", timeout=15000)
    assert "Fonderie de FROZEN" in page.text_content("#fdry-operation") and "arrivée voulue à" in page.text_content("#fdry-operation")
    page.click("#fdry-scan")
    page.wait_for_selector("#fdry-rows tr", timeout=30000)
    # Seul le Recycleur II est proposé : Concorde (Recycleur I seulement) et Strate (rien) sont absentes.
    assert page.locator("#fdry-rows tr").count() == 1 and page.locator("#fdry-table").is_visible()
    assert "Recycleur I (" not in page.inner_text("#fdry-table") and page.locator("#fdry-rows input").count() == 1
    row = page.locator("#fdry-rows tr", has_text="6-79-Egide")
    row.locator("input").first.fill("2")
    row.locator("input").first.dispatch_event("change")
    page.wait_for_function("document.querySelector('#fdry-rows input[data-planet=\"6-79-Egide\"]').value === '2'", timeout=5000)
    assert bot.foundry_store.state()["selection"] == {"6-79-Egide": {"Recycleur II": 2}}
    row.locator("button", has_text="Tout").click()  # « Tout » : tout le stock de Recycleur II (3)
    page.wait_for_function("document.querySelector('#fdry-rows input[data-planet=\"6-79-Egide\"][data-unit=\"Recycleur II\"]').value === '3'", timeout=5000)
    page.click("#fdry-arm")  # fonctionnalité éteinte : refusé
    page.wait_for_function("document.querySelector('#fdry-msg').textContent.includes('désactivée')", timeout=5000)
    bot.scheduler.update("foundry", {"enabled": True})
    page.click("#fdry-arm")
    page.wait_for_function("document.querySelector('#fdry-status').textContent.includes('Envoi programmé vers B18 55 83')", timeout=60000)
    assert bot.foundry_store.state()["armed"]["planets"][0]["counts"] == {"Recycleur II": 3}
    row = page.locator("#fdry-plan-rows tr", has_text="6-79-Egide")  # le plan montre l'heure de départ de la planète (ici inconnue avant l'impact)
    assert page.locator("#fdry-plan").is_visible() and "après l'impact" in row.inner_text() and "3 × Recycleur II" in row.inner_text() and "Recycleur I +" not in row.inner_text()
    page.click("#fdry-disarm")
    page.wait_for_function("document.querySelector('#fdry-status').textContent.includes('Rien de programmé')", timeout=5000)
    assert errors == []


def test_errants_panel_saves_the_time_and_shows_the_ranking_with_positions(ui):
    page, errors, app = ui
    store = app.state.bot.errants
    store.save_result([{"name": "Ann", "faction": "haldens", "points": 5000, "planets": [{"planet": "Ann 1", "address": "A01 02 03"}]},
                       {"name": "Kairo", "faction": "noctes", "points": 981686996,
                        "planets": [{"planet": "Kairo 7", "address": "M69 34 68"}, {"planet": "Kairo 2", "address": "B05 10 20"}]}], "manuel", True)
    page.goto(page.base + "/reglages#errants")
    page.wait_for_selector("#err-body tr.errant-row")
    rows = page.locator("#err-body tr.errant-row")
    assert [rows.nth(i).locator("td").all_text_contents()[:3] for i in range(2)] == [["1", "Kairo", "Noctes"], ["2", "Ann", "Haldens"]]
    assert "981" in rows.nth(0).locator("td").nth(3).text_content() and rows.nth(0).locator("td").nth(4).text_content() == "2"
    assert page.locator(".errant-places").count() == 0
    rows.nth(0).click()  # un clic sur l'Errant déplie toutes ses positions (triées)
    assert page.locator(".errant-places li span").all_text_contents() == ["Kairo 2 — B05 10 20 ", "Kairo 7 — M69 34 68 "]
    assert page.get_attribute("#err-body tr.errant-row button", "aria-expanded") == "true"
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.locator(".errant-places li").nth(1).locator("button.copy-coords").click()  # copie l'adresse de la ligne, sans replier l'Errant
    page.wait_for_function("document.querySelector('.errant-places li:nth-child(2) button').textContent.startsWith('Copié')")
    assert page.evaluate("navigator.clipboard.readText()") == "M69 34 68" and page.locator(".errant-places").count() == 1
    page.wait_for_timeout(2000)  # « Copié ✓ » reste affiché tant qu'une autre adresse n'est pas copiée
    assert page.locator(".errant-places li button").all_text_contents() == ["Copier", "Copié ✓"]
    page.locator(".errant-places li").nth(0).locator("button.copy-coords").click()
    page.wait_for_function("document.querySelector('.errant-places li:nth-child(1) button').textContent.startsWith('Copié')")
    assert page.locator(".errant-places li button").all_text_contents() == ["Copié ✓", "Copier"]  # l'ancien bouton redevient « Copier »
    rows.nth(0).click()
    rows.nth(0).click()  # replier puis déplier redessine la liste : le dernier copié garde son état
    assert page.locator(".errant-places li button").all_text_contents() == ["Copié ✓", "Copier"]
    rows.nth(0).click()
    assert page.locator(".errant-places").count() == 0
    assert "2 Errant(s), 3 planète(s)" in page.text_content("#err-summary")
    page.fill("#err-time", "03:45")
    page.click("#err-save")
    page.wait_for_function("document.getElementById('err-msg').textContent === 'Enregistré.'")
    assert store.settings() == {"time": "03:45"} and "03:45" in page.text_content("#err-next")
    page.click("#err-clear")
    page.wait_for_function("document.getElementById('err-msg').textContent.includes('Plus de scan')")
    assert store.settings() == {"time": ""} and "Aucun scan automatique" in page.text_content("#err-next")
    app.state.bot.errant_scan.start = lambda source="manuel": "le bot n'est pas dans une partie"  # refus simulé : pas de vrai scan ici
    page.click("#err-start")  # refusé avec le message du bot, en français
    page.wait_for_function("document.getElementById('err-msg').textContent.includes('partie')")
    assert "error" in page.get_attribute("#err-msg", "class") and page.text_content("#err-status") == "Aucun scan lancé."
    assert errors == []


def test_errants_panel_switches_between_the_ranking_and_the_groups_by_planet(ui):
    from app.errant_geo import fit, units
    page, errors, app = ui
    bot = app.state.bot
    bot.errants.save_result([{"name": "Ann", "faction": "haldens", "points": 5000, "planets": [{"planet": "Ann 1", "address": "A01 02 03"}]},
                             {"name": "Kairo", "faction": "noctes", "points": 981686996,
                              "planets": [{"planet": "Kairo 7", "address": "M69 34 68"}, {"planet": "Kairo 2", "address": "A05 10 20"}]}], "manuel", True)
    bot.supervisor.scanned_planets = [{"name": "Colonie 1", "coords": "M69 40 10"}, {"name": "Colonie 2", "coords": "A05 12 22"}]
    page.goto(page.base + "/reglages#errants")
    page.wait_for_selector("#err-body tr.errant-row")
    page.check("input[name=err-view][value=planets]")
    assert page.is_hidden("#err-ranking") and "pas connue" in page.text_content("#err-groups-note")  # pas encore de calibrage
    scale, origins = (5.0, -4.4), {"M": (0.0, 0.0), "A": (-9000.0, 4000.0)}  # positions « réelles » simulées de la carte
    measures = [(a, origins[a[0]][0] + scale[0] * units(a)[1], origins[a[0]][1] + scale[1] * units(a)[2])
                for a in ("M69 34 68", "M69 37 24", "M97 50 19", "A05 10 20", "A03 70 10", "A12 33 90")]
    bot.errants.save_geometry(fit(measures))
    page.wait_for_function("document.querySelector('#err-groups-note').textContent.includes('Distances')", timeout=8000)
    blocks = page.locator("#err-groups details")
    assert blocks.count() == 2 and "Colonie 1 (M69 40 10) — 1 planète" in blocks.nth(0).locator("summary").text_content()
    blocks.nth(1).locator("summary").click()
    cells = blocks.nth(1).locator("tbody tr").nth(0).locator("td").all_text_contents()
    assert cells[:2] == ["1", "Kairo"] and cells[4].startswith("Kairo 2 — A05 10 20") and cells[5] != "?"
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    blocks.nth(1).locator("tbody tr").nth(0).locator("button.copy-coords").click()
    page.wait_for_function("document.querySelector('#err-groups details:nth-child(2) button.copy-coords').textContent.startsWith('Copié')")
    page.wait_for_timeout(2000)
    assert blocks.nth(1).locator("button.copy-coords").first.text_content() == "Copié ✓"  # reste tant qu'une autre adresse n'est pas copiée
    assert page.evaluate("navigator.clipboard.readText()") == "A05 10 20"
    page.reload()
    page.wait_for_selector("#err-groups details")  # le choix d'affichage est gardé
    assert page.is_checked("input[name=err-view][value=planets]") and page.is_hidden("#err-ranking")
    page.check("input[name=err-view][value=points]")
    assert page.is_visible("#err-ranking") and page.is_hidden("#err-groups")
    assert errors == []


def test_errants_probe_section_saves_the_settings_lists_the_retained_errants_and_copies_a_position(ui):
    page, errors, app = ui
    bot = app.state.bot
    bot.supervisor.scanned_planets = [{"name": "Colonie 1", "coords": "M69 40 10"}]
    bot.probes.replace_settings({"planet": "", "count": 50, "method": "pilier", "minimums": {"Fer": 1_000_000, "Cristal": 0, "Éther": 0}, "delay_hours": 24})
    rich = {"name": "Kairo", "planet": "Kairo 7", "faction": "noctes", "points": 5}
    bot.probes.record("M69 34 68", rich, "done", "sonde", {"Fer": 5_000_000, "Cristal": 12, "Éther": 3}, True, "06/12/2026 09:54")
    bot.probes.record("B05 10 20", {**rich, "name": "Ann", "planet": "Ann 1", "faction": "haldens"}, "done", "pilier", {"Fer": 10, "Cristal": 1, "Éther": 1}, False, "")
    bot.probes.add_session({"day": "06/12/2026", "started": "09:50:01", "planet": "Colonie 1", "method": "sonde", "count": 50, "probed": 2, "over": 1,
                            "skipped": 3, "errors": 0, "message": "terminé"})
    page.goto(page.base + "/reglages#errants")
    page.wait_for_selector("#probe-body tr")
    rows = page.locator("#probe-body tr")
    assert rows.count() == 1  # seul l'Errant au-dessus d'un minimum est listé (Ann reste connue, pour ne pas être resondée)
    cells = rows.nth(0).locator("td").all_text_contents()
    assert cells[:2] == ["Kairo", "Noctes"] and cells[2].startswith("Kairo 7 — M69 34 68") and cells[3] == "Attaqué" and "5" in cells[4] and cells[7:] == ["09:54", "Sonde"]
    assert rows.nth(0).locator("td.over").all_text_contents() == [cells[4]]  # seul le Fer dépasse son minimum
    assert "Errants retenus (1)" in page.text_content("#probe-retained-title") and "Séances effectuées (1)" in page.text_content("#probe-sessions-title")
    assert page.locator("#probe-sessions tr").nth(0).locator("td").all_text_contents()[:6] == ["06/12/2026", "09:50:01", "Colonie 1", "Sonde", "2", "1"]
    # Filtre par faction (GRAZI-258) : affichage seulement, les réglages du bot ne bougent pas
    filtre = page.locator("#probe-filter input[data-faction]")
    assert filtre.count() == 3 and page.locator("#probe-filter input:checked").count() == 3
    page.locator("#probe-filter input[data-faction='noctes']").uncheck()
    page.wait_for_function("document.querySelectorAll('#probe-body tr').length === 0")
    assert "0 affichés sur 1" in page.text_content("#probe-retained-title") and "Aucune ne correspond" in page.text_content("#probe-retained-note")
    page.locator("#probe-filter input[data-faction='noctes']").check()
    page.wait_for_function("document.querySelectorAll('#probe-body tr').length === 1")
    assert "Errants retenus (1)" in page.text_content("#probe-retained-title") and bot.probes.settings()["factions"] == ["noctes", "veyrs", "haldens"]
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    rows.nth(0).locator("button.copy-coords").click()
    # « Attaqué » (GRAZI-175) : la ligne est barrée, le bouton devient « Rétablir », et la marque est gardée par le bot
    rows.nth(0).get_by_role("button", name="Attaqué").click()
    page.wait_for_function("document.querySelector('#probe-body tr.attacked') !== null")
    assert rows.nth(0).locator("td").first.evaluate("e => getComputedStyle(e).textDecorationLine") == "line-through"
    assert rows.nth(0).get_by_role("button", name="Rétablir").count() == 1 and bot.probes.retained()[0]["attacked"] is True
    rows.nth(0).get_by_role("button", name="Rétablir").click()
    page.wait_for_function("document.querySelector('#probe-body tr.attacked') === null")
    page.wait_for_function("document.querySelector('#probe-body button.copy-coords').textContent.startsWith('Copié')")
    assert page.evaluate("navigator.clipboard.readText()") == "M69 34 68"
    page.select_option("#probe-planet", "Colonie 1")
    page.select_option("#probe-method", "sonde")
    page.fill("#probe-count", "20")
    page.fill("#probe-minimums input[aria-label='Minimum Cristal']", "500")
    page.click("#probe-save")
    page.wait_for_function("document.getElementById('probe-msg').textContent === 'Enregistré.'")
    assert bot.probes.settings() == {"planet": "Colonie 1", "count": 20, "method": "sonde", "delay_hours": 24,
                                     "minimums": {"Fer": 1_000_000, "Cristal": 500, "Éther": 0}, "factions": ["noctes", "veyrs", "haldens"], "nearest_first": False}
    # Factions (GRAZI-183) : une case par faction, toutes cochées au départ ; décocher les Veyrs est enregistré, tout décocher est refusé
    boxes = page.locator("#probe-factions input[data-faction]")
    assert boxes.count() == 3 and page.locator("#probe-factions input:checked").count() == 3
    boxes.nth(1).uncheck()
    page.click("#probe-save")
    page.wait_for_function("document.getElementById('probe-msg').textContent === 'Enregistré.'")
    assert bot.probes.settings()["factions"] == ["noctes", "haldens"]
    for i in range(3):
        boxes.nth(i).uncheck()
    page.click("#probe-save")
    page.wait_for_function("document.getElementById('probe-msg').textContent.includes('au moins une faction')")
    boxes.nth(0).check()
    bot.errant_probe.start = lambda reuse=False: "aucun Errant classé pour cette planète"  # refus simulé : pas de vraie séance ici
    page.click("#probe-start")
    page.wait_for_function("document.getElementById('probe-msg').textContent.includes('aucun Errant classé')")
    assert "error" in page.get_attribute("#probe-msg", "class") and page.text_content("#probe-status") == "Aucune séance"
    page.fill("#probe-count", "0")
    page.click("#probe-save")  # refusé par le bot, en français
    page.wait_for_function("document.getElementById('probe-msg').textContent.includes('Nombre de cibles')")
    assert errors == []


def test_exploration_panel_sets_departure_planets_simultaneous_expeditions_and_a_send_per_planet(ui):
    page, errors, _ = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#explorations")
    page.wait_for_function("document.querySelectorAll('#exp-planets .planet-grid input').length === 3", timeout=10000)
    saved = lambda: page.evaluate("fetch('/api/explorations').then((r) => r.json()).then((d) => d.settings)")  # noqa: E731
    # toutes les planètes : un seul nombre d'expéditions simultanées, pas de réglages par planète
    assert page.is_visible("#exp-copies-label") and page.is_disabled("#exp-per-planet")
    page.select_option("#exp-composition", "manual")
    page.fill("#exp-units input[aria-label='Quantité Rempart de Fer']", "1500")
    page.fill("#exp-copies", "3")
    page.select_option("#exp-duration", "4")
    assert "3 expéditions simultanées depuis chaque planète (4 h, par les Piliers, 1500 × Rempart de Fer)" in page.text_content("#exp-summary")
    page.click("#exp-save")
    page.wait_for_function("document.getElementById('exp-msg').textContent === 'Enregistré.'")
    s = saved()
    assert (s["composition"], s["units"], s["copies"], s["duration"], s["planets"], s["per_planet"]) == ("manual", {"Rempart de Fer": 1500}, 3, 4, [], False)
    # planètes choisies : un nombre par planète cochée
    page.check("#exp-planets input[value='some']")
    page.click("#exp-save")  # aucune planète cochée : refusé
    assert "Cochez au moins une planète" in page.text_content("#exp-msg")
    page.check("#exp-planets input[aria-label^='8-50-Concorde']")
    page.check("#exp-planets input[aria-label^='6-79-Egide']")
    assert page.is_hidden("#exp-copies-label") and page.is_enabled("#exp-per-planet")
    page.fill("input[aria-label='Expéditions simultanées : 8-50-Concorde']", "7")
    assert "7 expéditions depuis 8-50-Concorde" in page.text_content("#exp-summary")
    # réglages différents par planète : chaque planète part de l'envoi commun, puis se modifie
    page.check("#exp-per-planet")
    assert page.input_value("select[aria-label='Durée de l\\'expédition : 6-79-Egide']") == "4"
    page.select_option("select[aria-label='Durée de l\\'expédition : 6-79-Egide']", "2")
    page.click("#exp-save")
    page.wait_for_function("document.getElementById('exp-msg').textContent === 'Enregistré.'")
    s = saved()
    planets = {p["name"]: p for p in s["planets"]}
    assert s["per_planet"] is True and planets["8-50-Concorde"]["copies"] == 7 and planets["6-79-Egide"]["copies"] == 1
    assert planets["6-79-Egide"]["send"]["duration"] == 2 and planets["8-50-Concorde"]["send"]["duration"] == 4
    # option décochée : l'envoi commun vaut pour toutes, les réglages par planète restent en mémoire
    page.uncheck("#exp-per-planet")
    assert page.locator("#exp-planet-rows .exp-send").count() == 0
    page.click("#exp-save")
    page.wait_for_function("document.getElementById('exp-msg').textContent === 'Enregistré.'")
    s = saved()
    assert s["per_planet"] is False and {p["name"]: p["send"]["duration"] for p in s["planets"]}["6-79-Egide"] == 2
    page.check("#exp-per-planet")
    assert page.input_value("select[aria-label='Durée de l\\'expédition : 6-79-Egide']") == "2"  # retrouvé
    page.uncheck("#exp-per-planet")  # l'envoi commun sert de nouveau : il doit être complet
    page.select_option("#exp-composition", "model")
    page.click("#exp-save")  # aucun modèle choisi : refusé avec un message en français
    page.wait_for_function("document.getElementById('exp-msg').classList.contains('error')")
    assert "modèle" in page.text_content("#exp-msg")
    assert errors == []


def test_exploration_panel_lets_the_player_tick_the_allowed_units_for_the_automatic_composition(ui):
    page, errors, _ = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#explorations")
    page.wait_for_function("document.querySelectorAll('#exp-planets .planet-grid input').length === 3", timeout=10000)
    page.select_option("#exp-composition", "auto")
    assert page.is_visible("#exp-units") and page.is_hidden("#exp-model-label")
    page.click("#exp-save")  # aucune unité cochée : refusé en français
    page.wait_for_function("document.getElementById('exp-msg').classList.contains('error')")
    assert "unité autorisée" in page.text_content("#exp-msg")
    page.check("#exp-units input[aria-label='Unité autorisée Soldat']")
    page.check("#exp-units input[aria-label='Unité autorisée Grand Transporteur']")
    assert "quantités calculées pour atteindre le plafond de gains, avec Soldat, Grand Transporteur" in page.text_content("#exp-summary")
    page.click("#exp-save")
    page.wait_for_function("document.getElementById('exp-msg').textContent === 'Enregistré.'")
    s = page.evaluate("fetch('/api/explorations').then((r) => r.json()).then((d) => d.settings)")
    assert (s["composition"], s["auto_units"]) == ("auto", ["Soldat", "Grand Transporteur"])
    page.select_option("#exp-method", "FLEET")  # la composition automatique n'existe que par les Piliers
    assert page.input_value("#exp-composition") == "model" and page.locator("#exp-composition option[value='auto']").count() == 0
    assert errors == []


def test_ships_panel_scans_the_models_then_sets_mode_quantity_and_several_planets(ui):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#ships")
    assert page.locator("#shp-add").is_disabled()  # aucun modèle connu tant que le scan n'a pas eu lieu
    page.click("#shp-scan")
    page.wait_for_function("document.querySelectorAll('#shp-scan-list li').length === 3", timeout=10000)
    assert "3 modèle(s)" in page.inner_text("#shp-scan-status")
    page.wait_for_function("document.querySelectorAll('#shp-add-item option').length === 3", timeout=10000)
    page.select_option("#shp-add-item", "Anode")
    page.select_option("#shp-add-mode", "target")
    assert page.is_disabled("#shp-add-repeat input[value='1']") and page.is_disabled("#shp-add-repeat input[value='0']")
    page.fill("#shp-add-amount", "60")
    page.wait_for_function("document.querySelectorAll('#shp-add-planets .planet-grid input').length === 3", timeout=10000)
    page.check("#shp-add-planets input[value='some']")
    page.check("#shp-add-planets input[aria-label^='6-79-Egide']")
    page.check("#shp-add-planets input[aria-label^='9-169-Strate']")
    page.click("#shp-add")
    page.select_option("#shp-add-item", "Plasmatique")
    page.select_option("#shp-add-mode", "max")
    page.check("#shp-add-repeat input[value='0']")  # MAX une seule fois
    assert page.is_checked("#shp-add-planets input[aria-label^='9-169-Strate']")  # le formulaire garde le dernier choix de planètes
    page.check("#shp-add-planets input[value='all']")  # on revient à « toutes »
    assert page.locator("#shp-add-amount-label").is_hidden()  # MAX : pas de quantité
    page.click("#shp-add")
    page.wait_for_function("document.querySelector('#shp-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.ships.get()["queue"] == [
        {"item": "Anode", "mode": "target", "amount": 60, "planets": ["6-79-Egide", "9-169-Strate"], "repeat": False},
        {"item": "Plasmatique", "mode": "max", "amount": 0, "planets": [], "repeat": False},
    ]
    page.select_option("select[aria-label='Mode de Plasmatique']", "fixed")
    page.check("input[aria-label='À chaque passage : Plasmatique']")
    page.fill("input[aria-label='Quantité de Plasmatique']", "3")
    page.click("button[aria-label='Monter : Plasmatique']")
    page.wait_for_function("document.querySelector('#shp-msg').textContent.includes('Enregistré')", timeout=5000)
    assert [(ln["item"], ln["mode"], ln["amount"], ln["repeat"]) for ln in app.state.bot.ships.get()["queue"]] == [("Plasmatique", "fixed", 3, True), ("Anode", "target", 60, False)]
    assert errors == []


def test_planet_choice_sorts_naturally_on_two_rows_and_checks_all(ui):
    page, errors, _ = ui
    page.goto(page.base + "/reglages#populations")
    page.wait_for_function("typeof window.planetChoice === 'function'")
    result = page.evaluate("""() => {
        const names = ['10-84-Silence', '2-69-Mnesis', 'Aurore-Bis', '1-146-Elyria', '12-13-Zenith'];
        const choice = window.planetChoice({ planets: names, selected: ['2-69-Mnesis'], name: 'essai' });
        document.body.append(choice.node);
        const grid = choice.node.querySelector('.planet-grid');
        const order = [...grid.querySelectorAll('label')].map((l) => l.textContent.trim());
        const before = choice.value();
        choice.node.querySelector("button[aria-label='Tout cocher : essai']").click();
        const all = choice.value();
        choice.node.querySelector("button[aria-label='Tout décocher : essai']").click();
        const none = choice.value();
        choice.node.querySelector("input[value='all']").click();
        const disabled = [...grid.querySelectorAll('input')].every((b) => b.disabled);
        return { order, cols: grid.style.getPropertyValue('--cols'), before, all, none, everything: choice.value(), disabled };
    }""")
    assert result["order"] == ["1-146-Elyria", "2-69-Mnesis", "10-84-Silence", "12-13-Zenith", "Aurore-Bis"]  # 1, 2, 10, 12, puis les noms
    assert result["cols"] == "3"  # 5 planètes sur 2 lignes : 3 + 2
    assert result["before"] == ["2-69-Mnesis"]
    assert result["all"] == result["order"]  # « Tout cocher » : la liste explicite des planètes connues
    assert result["none"] is None  # « Planètes choisies » sans case cochée : refusé par la page
    assert result["everything"] == [] and result["disabled"]  # « Toutes les planètes » : cases grisées
    assert errors == []


def test_a_line_removed_by_the_bot_disappears_from_the_page(ui):
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#components")
    assert page.locator("#cmp-add, #cmp-add-item, #cmp-add-mode, #cmp-add-amount").count() == 0  # plus de liste déroulante : on ne passe que par le tableau
    page.wait_for_function("document.querySelectorAll('#cmp-inv td[data-planet]').length > 0", timeout=5000)
    page.fill("#cmp-tool-amount", "150")  # mode par défaut : nombre à atteindre
    cell = "#cmp-inv tr[data-item='canon-laser'] td[data-planet='6-79-Egide']"
    assert page.text_content(cell + " .lv") == "—"  # pas encore relevé
    page.click("#cmp-inv-refresh")
    page.wait_for_function("document.querySelector('#cmp-inv tr[data-item=\"canon-laser\"] td[data-planet] .lv').textContent !== '—'", timeout=30000)
    assert page.text_content(cell + " .lv") == "100"  # effectif lu dans l'onglet Composants du Chantier spatial
    assert page.locator("#cmp-inv button[aria-expanded]").evaluate_all("b => b.map(x => x.textContent.trim().split(' · ')[0])") == ["Infrastructures", "Hangars", "Armement", "Blindages", "Boucliers", "Propulsion"]
    assert page.locator("#cmp-inv tr[data-item]").count() == 37
    assert page.locator("#cmp-inv").evaluate("e => getComputedStyle(e).maxHeight === 'none' && e.scrollHeight <= e.clientHeight + 1")
    page.fill("#cmp-tool-amount", "")  # champ vidé : les boutons se grisent au lieu de garder l'ancien nombre
    assert page.locator("#cmp-inv button.add-level:not([disabled])").count() == 0
    page.fill("#cmp-tool-amount", "150")
    page.click(cell + " button.add-level")
    page.wait_for_function("document.querySelector('#cmp-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.components.get()["queue"] == [{"item": "canon-laser", "mode": "target", "amount": 150, "planets": ["6-79-Egide"], "repeat": False}]
    assert page.locator("#cmp-queue li[data-item='canon-laser']").count() == 1
    assert page.text_content(cell + " .lv") == "100 → 150"
    app.state.bot.components.replace({"queue": []})  # le bot retire la ligne atteinte
    page.wait_for_function("document.querySelectorAll('#cmp-queue li.empty-state').length === 1", timeout=8000)
    assert errors == []


def test_the_devices_tab_creates_a_quantity_line_and_a_minimum_line_from_the_table(ui):
    """Appareils spé (GRAZI-241) : un bouton de case crée la ligne de la planète, en « quantité » ou en « minimum »."""
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#devices")
    assert page.locator("#tab-devices").text_content().strip() == "Appareils spé"
    assert page.locator(".side-nav").evaluate("n => n.textContent.indexOf('Appareils spé') > n.textContent.indexOf('Composants') && n.textContent.indexOf('Appareils spé') < n.textContent.indexOf('Opérations')")
    page.wait_for_function("document.querySelectorAll('#dev-inv td[data-planet]').length > 0", timeout=5000)
    page.click("#dev-inv-refresh")
    cell = "#dev-inv tr[data-item='sonde-spatiale'] td[data-planet='6-79-Egide']"
    page.wait_for_function("document.querySelector('#dev-inv tr[data-item=\"sonde-spatiale\"] td[data-planet] .lv').textContent !== '—'", timeout=30000)
    assert "".join(ch for ch in page.text_content(cell + " .lv") if ch.isdigit()) == "3987"  # effectif lu sur la page du jeu (espaces fines ignorées)
    assert page.locator("#dev-inv tr[data-item]").count() == 8
    shuttle = page.locator("#dev-inv tr[data-item='foreuse-orbitale'] + tr[data-item='navette-de-forage']")
    assert shuttle.is_visible() and "Navette de forage" in shuttle.inner_text()
    assert shuttle.locator("td[data-planet] .lv").all_text_contents() == ["2"] * 3
    page.fill("#dev-tool-amount", "4000")  # mode par défaut : nombre à atteindre = quantité minimum sur la planète
    page.click(cell + " button.add-level")
    page.wait_for_function("document.querySelector('#dev-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.devices.get()["queue"] == [{"item": "sonde-spatiale", "mode": "target", "amount": 4000, "planets": ["6-79-Egide"], "repeat": True}]
    app.state.bot.devices.replace({"queue": []})
    page.wait_for_function("document.querySelectorAll('#dev-queue li.empty-state').length === 1", timeout=8000)
    assert errors == []


def test_each_device_cell_has_a_minimum_field_that_writes_the_minimum_of_that_planet(ui):
    """Appareils spé (GRAZI-241) : un champ sous l'effectif de chaque case ; il crée, change ou retire la ligne « minimum » de la planète."""
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.goto(page.base + "/reglages#devices")
    page.wait_for_function("document.querySelectorAll('#dev-inv td[data-planet]').length > 0", timeout=5000)
    page.click("#dev-inv-refresh")
    page.wait_for_function("document.querySelector('#dev-inv tr[data-item=\"sonde-spatiale\"] td[data-planet] .lv').textContent !== '—'", timeout=30000)
    cell = "#dev-inv tr[data-item='sonde-spatiale'] td[data-planet='6-79-Egide']"
    field = cell + " input.min-field"
    assert page.locator("#dev-inv input.min-field").count() == 8 * 3  # une case par appareil et par planète
    assert page.locator("#dev-inv tr[data-item='navette-de-forage'] input.min-field").count() == 3
    assert page.get_attribute(field, "aria-label") == "Minimum de Sonde Spatiale sur 6-79-Egide"
    page.fill(field, "4000")
    page.press(field, "Enter")
    page.wait_for_function("document.querySelector('#dev-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.devices.get()["queue"] == [{"item": "sonde-spatiale", "mode": "target", "amount": 4000, "planets": ["6-79-Egide"], "repeat": True}]
    assert "→" in page.text_content(cell + " .lv")  # case jaune : sous le minimum voulu
    assert page.locator("#dev-queue li[data-item='sonde-spatiale']").count() == 1
    page.fill(field, "3000")
    page.press(field, "Enter")
    page.wait_for_function("document.querySelector('#dev-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.devices.get()["queue"][0]["amount"] == 3000 and len(app.state.bot.devices.get()["queue"]) == 1
    page.fill(field, "")  # champ vidé : plus de minimum sur cette planète
    page.press(field, "Enter")
    page.wait_for_function("document.querySelectorAll('#dev-queue li.empty-state').length === 1", timeout=5000)
    page.wait_for_function("document.querySelector('#dev-msg').textContent.includes('Enregistré')", timeout=5000)
    assert app.state.bot.devices.get()["queue"] == []
    page.fill(field, "-3")
    page.press(field, "Enter")
    assert "entier" in page.text_content("#dev-msg") and app.state.bot.devices.get()["queue"] == []
    assert errors == []


def test_discord_panel_saves_without_ever_showing_the_token(ui):
    """Onglet Discord : le jeton se saisit mais ne se relit pas ; « Oublier le jeton » le retire."""
    page, errors, _ = ui
    token = "T" * 24 + "." + "u" * 6 + "." + "v" * 27
    page.goto(page.base + "/reglages#discord")
    page.fill("#dc-token", token)
    assert page.locator("#dc-owner, #dc-guild, #dc-channel").count() == 0  # le jeton suffit
    page.click("#dc-save")
    page.wait_for_function("document.querySelector('#dc-msg').textContent.includes('Enregistré')", timeout=5000)
    assert page.input_value("#dc-token") == "" and "vvvv" in page.get_attribute("#dc-token", "placeholder")
    assert token not in page.content() and page.is_enabled("#dc-forget")
    page.click("#dc-forget")
    page.wait_for_function("document.querySelector('#dc-forget').disabled", timeout=5000)
    assert not errors


def test_combat_recycle_panel_saves_the_settings_reads_the_sensors_and_cancels(ui, game):
    page, errors, app = ui
    bot = app.state.bot
    assert len(page.request.post(page.base + "/api/planets/scan").json()["planets"]) == 3
    game.set_movements([{"type": "Attaque", "arrival": "12:00:00", "countdown": "00:10:00", "end": time.time() + 3000, "no_recall": True,
                         "origin": {"planet": "6-79-Egide", "coords": "M69 38 06", "player": "KameGrazi"},
                         "destination": {"planet": "Cible", "coords": "K10 20 30", "player": "Autre"}}])
    page.goto(page.base + "/reglages#combat")
    page.wait_for_selector("#cmb-delay")
    assert page.input_value("#cmb-delay") == "30" and page.is_checked("#cmb-solo") and page.is_checked("#cmb-defense")
    page.fill("#cmb-delay", "45")
    page.uncheck("#cmb-defense")
    page.click("#cmb-save")
    page.wait_for_function("document.querySelector('#cmb-msg').textContent === 'Enregistré.'", timeout=5000)
    assert bot.combat_recycle_store.get() == {"delay_s": 45, "solo": True, "defense": False, "scan_minutes": 3}
    page.fill("#cmb-delay", "9999")
    page.click("#cmb-save")  # refusé par le bot
    page.wait_for_function("document.querySelector('#cmb-msg').className.includes('error')", timeout=5000)
    assert page.locator("#cmb-cancel").is_disabled() and not page.locator("#cmb-table").is_visible()
    page.fill("#cmb-delay", "45")
    page.click("#cmb-save")
    page.click("#cmb-scan-now")
    page.wait_for_selector("#cmb-rows tr", timeout=30000)
    row = page.locator("#cmb-rows tr").first
    assert "Mon attaque" in row.inner_text() and "6-79-Egide" in row.inner_text() and "K10 20 30" in row.inner_text() and "en attente" in row.inner_text()
    assert "1 recyclage(s) en attente" in page.text_content("#cmb-status") and "désactivée" in page.text_content("#cmb-status")
    page.click("#cmb-cancel")
    page.wait_for_function("document.querySelector('#cmb-rows tr').innerText.includes('annulé par vous')", timeout=5000)
    assert errors == []


def _probe_page_with_one_retained(ui):
    page, errors, app = ui
    bot = app.state.bot
    bot.supervisor.scanned_planets = [{"name": "Colonie 1", "coords": "M69 40 10"}]
    rich = {"name": "Kairo", "planet": "Kairo 7", "faction": "noctes", "points": 5}
    bot.probes.record("M69 34 68", rich, "done", "sonde", {"Fer": 5_000_000, "Cristal": 12, "Éther": 3}, True, "06/12/2026 09:54")
    bot.probes.replace_settings({"planet": "", "count": 50, "method": "pilier", "minimums": {"Fer": 1_000_000, "Cristal": 0, "Éther": 0}, "delay_hours": 24})
    page.goto(page.base + "/reglages#errants")
    page.wait_for_selector("#probe-body tr")
    return page, errors, bot


def test_errants_probe_clear_list_button_hides_the_list_but_keeps_the_memory(ui):
    """GRAZI-264 : « Vider la liste » vide le tableau des retenus ; refuser la confirmation ne change rien ; la mémoire est gardée."""
    page, errors, bot = _probe_page_with_one_retained(ui)
    page.accept_dialogs = False
    page.click("#probe-clear-list")
    assert page.locator("#probe-body tr").count() == 1 and "Vider la liste" in page.dialogs[-1] and "mémoire" in page.dialogs[-1]
    page.accept_dialogs = True
    page.click("#probe-clear-list")
    page.wait_for_function("document.querySelectorAll('#probe-body tr').length === 0")
    assert bot.probes.retained() == [] and "M69 34 68" in bot.probes.records() and bot.probes.settings()["count"] == 50
    assert "mémoire des planètes déjà sondées est gardée" in page.text_content("#probe-msg")
    assert errors == []


def test_errants_probe_clear_memory_button_forgets_the_probed_planets_but_keeps_the_list(ui):
    """GRAZI-264 : « Vider la mémoire » rend les planètes sondables ; la liste des retenus reste affichée."""
    page, errors, bot = _probe_page_with_one_retained(ui)
    page.accept_dialogs = False
    page.click("#probe-clear-memory")
    assert not bot.probes.records()["M69 34 68"].get("forgotten") and "Oublier" in page.dialogs[-1]
    page.accept_dialogs = True
    page.click("#probe-clear-memory")
    page.wait_for_function("document.getElementById('probe-msg').textContent.includes('Mémoire vidée')")
    assert page.locator("#probe-body tr").count() == 1 and len(bot.probes.retained()) == 1
    assert bot.probes.records()["M69 34 68"]["forgotten"] is True
    assert errors == []


def test_errants_probe_summary_shows_planet_factions_progress_state_and_four_counts(ui):
    """GRAZI-264 : le résumé de séance tient en quelques lignes : classement, avancement coloré, quatre chiffres."""
    page, errors, bot = _probe_page_with_one_retained(ui)
    assert page.text_content("#probe-status") == "Aucune séance" and page.text_content("#probe-progress") == "– / –"
    assert page.text_content("#probe-n-probed") == "–" and "Choisissez une planète de départ." in page.text_content("#probe-summary")
    bot.errant_probe._status = {**bot.errant_probe.status(), "running": False, "started": "16:52:14", "finished": "16:57:04", "planet": "Colonie 1",
                                "method": "pilier", "count": 50, "sent": 50, "probed": 50, "over": 4, "skipped": 11, "errors": 2, "message": "terminé"}
    page.reload()
    page.wait_for_function("document.getElementById('probe-status').textContent === 'Terminé'")
    assert page.text_content("#probe-progress") == "50 / 50" and "done" in page.get_attribute("#probe-status", "class")
    assert [page.text_content(f"#probe-n-{k}") for k in ("probed", "over", "skipped", "errors")] == ["50", "4", "11", "2"]
    assert "Séance : Colonie 1" in page.text_content("#probe-session")
    bot.errant_probe._status = {**bot.errant_probe.status(), "running": True, "sent": 32, "message": "sondage en cours"}
    page.wait_for_function("document.getElementById('probe-status').textContent === 'En cours'", timeout=8000)
    assert page.text_content("#probe-progress") == "32 / 50" and page.is_disabled("#probe-clear-list") and page.is_disabled("#probe-clear-memory")
    assert errors == []


def test_the_quests_tab_has_a_saved_safety_margin_and_a_theme_order_in_the_table(ui):
    page, errors, app = ui
    page.goto(page.base + "/reglages#quests")
    page.wait_for_function("document.getElementById('quests-list').children.length > 0", timeout=5000)
    assert page.locator("#quests-margin").input_value() == "25" and page.locator("#quests-simulate").count() == 1
    assert page.locator("#quests-priority").count() == 0  # plus de liste de priorité séparée : l'ordre est dans le tableau des thèmes
    rows = page.locator(".quest-table").first.locator("tbody tr")
    assert rows.first.get_attribute("data-key") == "alliance_technology_donations" and "Dons d'alliance" in rows.first.inner_text()
    page.locator("#quests-margin").fill("40")
    page.locator("#quests-margin").dispatch_event("change")
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    assert app.state.bot.quest_settings.margin_percent() == 40
    page.get_by_label("Descendre : Faire don de technologies d’alliance", exact=True).click()
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    assert app.state.bot.quest_settings.priority()[1] == "alliance_technology_donations"
    assert rows.nth(1).get_attribute("data-key") == "alliance_technology_donations" and rows.first.get_attribute("data-key") != "alliance_technology_donations"
    page.locator("#quests-margin").fill("95")
    page.locator("#quests-margin").dispatch_event("change")
    assert "de 0 à 90" in page.locator("#quests-msg").inner_text() and page.locator("#quests-margin").input_value() == "40"
    # ordre de la page : réglage du choix, puis les thèmes, puis les cartes du dernier relevé et les boutons
    order = page.evaluate("""() => ['quests-margin', 'quests-list', 'quests-scan'].map((id) => document.getElementById(id).getBoundingClientRect().top)""")
    assert order == sorted(order)
    assert "④" not in page.locator("#panel-quests").inner_text() and "①" not in page.locator("#panel-quests").inner_text()
    assert errors == []


def test_settings_menu_and_panel_scroll_on_their_own_without_moving_the_page(ui):
    page, errors, app = ui
    page.set_viewport_size({"width": 1280, "height": 500})
    page.goto(page.base + "/reglages#features")
    page.wait_for_selector(".side-nav [role=tab]")
    read = "() => ({side: document.querySelector('.side').scrollTop, panels: document.querySelector('.panels').scrollTop, page: window.scrollY})"
    # le menu dépasse l'écran : il défile seul
    assert page.evaluate("() => { const s = document.querySelector('.side'); return s.scrollHeight > s.clientHeight }")
    start = page.evaluate(read)
    page.mouse.move(100, 300)
    page.mouse.wheel(0, 400)
    page.wait_for_timeout(300)
    moved = page.evaluate(read)
    assert moved["side"] > 0 and moved["panels"] == start["panels"] and moved["page"] == 0, (start, moved)
    # le panneau de droite défile seul, le menu reste où il est
    page.mouse.move(800, 300)
    page.mouse.wheel(0, 400)
    page.wait_for_timeout(300)
    after = page.evaluate(read)
    assert after["panels"] > 0 and after["side"] == moved["side"] and after["page"] == 0
    assert errors == []


def test_scrollbars_use_the_accent_colour_instead_of_the_browser_grey(ui):
    page, errors, app = ui
    css = page.request.get(page.base + "/static/style.css").text()
    thumb = css.split("*::-webkit-scrollbar-thumb {")[1].split("}")[0]
    hover = css.split("*::-webkit-scrollbar-thumb:hover {")[1].split("}")[0]
    # poignée cyan de la charte (pas de gris), plus vive au survol ; Firefox : scrollbar-color sur l'accent
    assert "var(--accent)" in thumb and "var(--accent)" in hover and "999px" in thumb
    assert "scrollbar-color: color-mix(in srgb, var(--accent)" in css


def _open_quests(page):
    page.goto(page.base + "/reglages#quests")
    page.reload()  # la page était déjà ouverte sur /reglages : un simple changement de #ancre ne recharge pas les données
    page.wait_for_function("document.getElementById('quests-list').children.length>0", timeout=5000)


def test_the_quests_tab_separates_automated_themes_from_never_automated_types(ui):
    page, errors, app = ui
    _open_quests(page)
    assert "36 types de quêtes dans le jeu ; le bot sait en remplir 19." in page.locator("#quests-status").inner_text()
    assert page.locator(".quest-table").first.locator("tbody tr").count() == 19  # les 19 types que le bot sait remplir (gains d'exploration compris)
    never = page.locator("details.quest-never")
    assert never.locator("tbody tr").count() == 17 and "Jamais en automatique (17 types)" in never.locator("summary").inner_text()
    assert "Mener des attaques PvP" in never.text_content() and "Obtenir des gains" not in never.text_content()  # liste repliée : text_content
    gains = page.locator(".quest-table").first.locator("tr[data-key=gain_exploration_value_pillars] .quest-info")
    assert "75 % du quota quotidien" in gains.get_attribute("title")  # détail dans l'infobulle : une ligne par thème
    assert "Mener des attaques PvP" not in page.locator(".quest-table").first.inner_text()  # plus dans le classement
    assert errors == []


def test_each_level_of_a_theme_has_its_own_box_saved_on_change(ui):
    page, errors, app = ui
    _open_quests(page)
    store = app.state.bot.quest_settings
    assert page.get_by_label("Violet : Terminer des fouilles", exact=True).is_checked()  # réglage de départ : tout coché pour les thèmes gérés
    page.get_by_label("Violet : Terminer des fouilles", exact=True).uncheck()
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    assert store.levels_off() == {"finish_excavations": ["Violet"]} and "finish_excavations" in store.accepts()
    page.get_by_label("Vert : Terminer des fouilles", exact=True).uncheck()
    page.get_by_label("Bleu : Terminer des fouilles", exact=True).uncheck()  # les trois décochés : le thème n'est plus automatisé
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    assert "finish_excavations" not in store.accepts() and "finish_excavations" not in store.levels_off()
    page.get_by_label("Bleu : Terminer des fouilles", exact=True).check()
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    assert "finish_excavations" in store.accepts() and store.levels_off() == {"finish_excavations": ["Vert", "Violet"]}
    page.reload()
    page.wait_for_function("document.getElementById('quests-list').children.length>0", timeout=5000)
    assert page.get_by_label("Bleu : Terminer des fouilles", exact=True).is_checked() and not page.get_by_label("Vert : Terminer des fouilles", exact=True).is_checked()
    assert errors == []


def test_the_order_mode_the_reroll_boxes_and_the_preview_are_saved_and_shown(ui):
    page, errors, app = ui
    bot = app.state.bot
    bot.quest_seen.record([{"title": "Terminer des fouilles : 12", "status": "Disponible", "xp": 700, "echos": 3, "duration": "8 h"},
                           {"title": "Terminer des bâtiments : 5", "status": "Disponible", "xp": 200, "echos": 1, "duration": "2 h"},
                           {"title": "Mener des attaques PvP : 3", "status": "Disponible", "xp": 200, "echos": 1, "duration": "2 h"}])
    _open_quests(page)
    assert page.locator("input[name=quests-order][value=xp]").is_checked()
    lines = page.locator("#quests-preview li").all_text_contents()
    assert "Terminer des fouilles : 12" in lines[0] and "violet, +700 XP" in lines[0] and "faisable" in lines[0]  # le plus d'XP d'abord
    assert "Terminer des bâtiments : 5" in lines[1] and "Mener des attaques PvP : 3" in lines[2] and "pas automatisée" in lines[2]
    page.locator("input[name=quests-order][value=theme]").check()
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    assert bot.quest_settings.order_mode() == "theme"
    page.get_by_label("Actualiser : Terminer des fouilles", exact=True).check()
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    assert "finish_excavations" in bot.quest_settings.rerolls()
    assert errors == []


def test_the_levels_show_the_seen_objective_or_the_declared_one_to_verify(ui):
    page, errors, app = ui
    app.state.bot.quest_seen.record([{"title": "Terminer des bâtiments : 15", "xp": 400, "echos": 2, "duration": "4 h"}])
    _open_quests(page)
    row = page.locator(".quest-table").first.locator("tr[data-key=finish_buildings]")
    text = row.inner_text()
    assert row.locator("label").nth(1).inner_text().strip() == "15"  # vu dans le jeu : le chiffre seul
    assert row.locator("label").nth(0).inner_text().split() == ["5", "à", "vérifier"]  # votre chiffre, pas encore vu
    assert "30" in row.locator("label").nth(2).inner_text() and "à vérifier" in row.locator("label").nth(2).inner_text()
    status = page.locator("#quests-status").inner_text()
    assert "Niveaux : 1 vus dans le jeu sur 108" in status and "79 à vérifier" in status and "28 sans information" in status
    assert errors == []


def test_quests_tab_screenshot_for_review(ui, tmp_path):
    """Capture de l'onglet (pour relecture visuelle) ; aucune vérification fonctionnelle."""
    import os

    page, errors, app = ui
    app.state.bot.quest_seen.record([{"title": "Terminer des fouilles : 12", "status": "Disponible", "xp": 700, "echos": 3, "duration": "8 h"},
                                     {"title": "Terminer des bâtiments : 5", "status": "Disponible", "xp": 200, "echos": 1, "duration": "2 h"}])
    page.set_viewport_size({"width": 1400, "height": 4200})
    _open_quests(page)
    page.evaluate("document.querySelector('details.quest-never').open = true")
    target = os.environ.get("QUESTS_SHOT")
    if target:
        page.locator("#panel-quests").screenshot(path=target)
    assert errors == []


def test_a_theme_can_be_moved_by_drag_and_drop_and_the_order_is_saved(ui):
    page, errors, app = ui
    page.set_viewport_size({"width": 1400, "height": 3000})  # tout le tableau visible : le glisser ne fait pas défiler la page
    _open_quests(page)
    rows = page.locator(".quest-table").first.locator("tbody tr")
    keys = lambda: [r.get_attribute("data-key") for r in rows.all()]  # noqa: E731
    before = keys()
    assert before[0] == "alliance_technology_donations"
    # on reste cliqué sur la ligne des dons et on la lâche sur la 4e ligne
    page.drag_and_drop("tr[data-key=alliance_technology_donations]", f"tr[data-key={before[3]}]")
    page.wait_for_function("document.getElementById('quests-msg').textContent === 'Enregistré.'", timeout=5000)
    after = keys()
    assert after[3] == "alliance_technology_donations" and after[:3] == before[1:4]
    prio = app.state.bot.quest_settings.priority()
    assert [k for k in prio if k in set(after)] == after  # l'ordre enregistré suit le tableau
    page.drag_and_drop("tr[data-key=alliance_technology_donations]", f"tr[data-key={after[0]}]")  # et on la remonte en tête
    page.wait_for_function("document.querySelector('.quest-table tbody tr').dataset.key === 'alliance_technology_donations'", timeout=5000)
    page.reload()
    page.wait_for_function("document.getElementById('quests-list').children.length>0", timeout=5000)
    assert keys() == before
    assert errors == []


def test_the_themes_table_is_compact_one_line_per_theme(ui):
    page, errors, app = ui
    page.set_viewport_size({"width": 1400, "height": 900})
    _open_quests(page)
    heights = page.locator(".quest-table").first.locator("tbody tr").evaluate_all("rows => rows.map((r) => r.getBoundingClientRect().height)")
    box = page.locator(".quest-table").first.bounding_box()
    assert len(heights) == 19 and max(heights) <= 40, heights  # aucune ligne sur deux ou trois lignes de texte
    assert box["height"] <= 800, box  # le tableau tient dans un écran
    wide = page.evaluate("() => { const t = document.querySelector('.quest-table'); return [t.scrollWidth, t.parentElement.clientWidth]; }")
    cols = page.evaluate("() => [...document.querySelector('.quest-table thead tr').children].map((c) => Math.round(c.getBoundingClientRect().width))")
    assert wide[0] <= wide[1] + 1, (wide, cols)  # pas de barre de défilement en largeur
    assert errors == []

def test_crew_calculator_scans_models_and_sums_quantities(ui, game):
    import httpx
    from playwright.sync_api import expect

    page, errors, app = ui
    bot = app.state.bot
    bot.api_session = {"base": game.url, "headers": {}}
    scout = {"id": "m1", "name": "Éclaireur", "stats": {"crewReq": {"pilote": 2, "technicien": 1}}}
    cargo = {"id": "m2", "name": "Cargo", "stats": {"crewReq": {"pilote": 1, "informaticien": 3}}}
    malformed = False

    def fake_join(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.url.path == "/join"
        model = {**cargo, "stats": {"crewReq": {"pilote": -1}}} if malformed else cargo
        return httpx.Response(200, json={"state": {"planets": [
            {"shipModels": [scout]}, {"shipModels": [scout, model]},
        ]}})

    bot.api_engine._transport = httpx.MockTransport(fake_join)
    page.get_by_role("link", name="Outils").click()
    tab = page.get_by_role("tab", name="Calculateur d’équipage", selected=True)
    panel = page.get_by_role("tabpanel", name="Calculateur d’équipage")
    expect(tab).to_be_visible()
    expect(panel).to_be_visible()
    expect(page).to_have_url(re.compile(r"/outils#equipage$"))
    assert tab.bounding_box()["x"] < panel.bounding_box()["x"]
    page.set_viewport_size({"width": 390, "height": 844})
    assert tab.bounding_box()["y"] < panel.bounding_box()["y"]
    page.set_viewport_size({"width": 1400, "height": 900})
    scan = page.get_by_role("button", name="Scanner les modèles")
    status = page.locator("#crew-status")
    scan.click()
    expect(status).to_have_text("2 modèles relevés.")
    scout_count = page.get_by_label("Vaisseaux souhaités pour Éclaireur")
    scout_count.fill("4")
    page.get_by_label("Vaisseaux souhaités pour Cargo").fill("3")
    totals = page.locator("#crew-totals")
    expect(totals.get_by_role("row", name="Pilote 11")).to_be_visible()
    expect(totals.get_by_role("row", name="Informaticien 9")).to_be_visible()
    expect(totals.get_by_role("row", name="Technicien 4")).to_be_visible()
    scout_count.fill("-1")
    expect(totals).to_contain_text("nombre entier positif ou nul")
    scout_count.fill("4")
    scan.click()
    expect(status).to_have_text("2 modèles relevés.")
    expect(scout_count).to_have_value("4")
    malformed = True
    scan.click()
    expect(status).to_contain_text("Le dernier relevé reste affiché.")
    expect(totals.get_by_role("row", name="Pilote 11")).to_be_visible()
    page.reload()
    expect(status).to_have_text("Dernier relevé chargé.")
    expect(scout_count).to_have_value("0")
    assert [action for action in game.actions() if action["kind"] != "view"] == []
    assert not errors


def test_retained_session_marker_precedes_last_visible_report(ui):
    page, errors, app = ui
    store = app.state.bot.probes
    for planet, hour in [("Colonie A", "09:12"), ("Colonie B", "10:34")]:
        for faction in ("noctes", "haldens"):
            name = f"{planet} {faction}"
            store.record(name, {"name": name, "planet": name, "faction": faction}, "done", "sonde",
                         {"Fer": 5, "Cristal": 0, "Éther": 0}, True, session_id=planet)
            store.records()[name]["at"] = f"2026-12-20 {hour}:00"
        store.add_session({"planet": planet, "session_id": planet, "started": hour + ":00"})
    page.goto(page.base + "/reglages#errants")
    page.wait_for_selector("#probe-body tr")
    cells = page.locator("#probe-body tr td:first-child")
    assert cells.all_text_contents() == [
        "Colonie B noctes", "session Colonie B - 10:34", "Colonie B haldens",
        "Colonie A noctes", "session Colonie A - 09:12", "Colonie A haldens",
    ]
    page.locator("#probe-filter input[data-faction='haldens']").uncheck()
    assert cells.all_text_contents() == [
        "session Colonie B - 10:34", "Colonie B noctes", "session Colonie A - 09:12", "Colonie A noctes",
    ]
    assert errors == []

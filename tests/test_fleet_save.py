"""Règles de départ et de réserve de Fleet Save."""

from datetime import datetime

import pytest
from tests.test_ui_pages import ui

from app.fleet_save import cargo, combat_departure, reserve_needed
from app.planning import DEFAULT_SETTINGS, TIMEZONE, validate

NOW = datetime(2026, 12, 21, 21, tzinfo=TIMEZONE)


def hours(*slots: tuple[str, str]) -> dict:
    return validate({"enabled": True, "days": {"mon": [{"start": a, "end": b} for a, b in slots]},
                     "offset_min": 0, "offset_max": 0})


ON = hours(("20:00", "22:00"))


@pytest.mark.parametrize("minutes,threshold,expected", [
    (45, 120, True), (45, 30, False), (60, 120, False), (75, 120, False), (45, 45, True),
])
def test_reserve(minutes: int, threshold: int, expected: bool) -> None:
    assert reserve_needed(NOW, ON, NOW.timestamp() + minutes * 60, threshold) is expected


def test_continuity() -> None:
    end = NOW.timestamp() + 4 * 3600
    assert reserve_needed(NOW, hours(("20:00", "22:00"), ("22:00", "02:00")), end, 300)
    assert not reserve_needed(NOW, hours(("20:00", "22:00"), ("22:01", "02:00")), end, 300)
    assert reserve_needed(NOW, DEFAULT_SETTINGS, end, 300)
    assert not reserve_needed(NOW, ON, None, 300)


def test_load() -> None:
    stocks = {"Fer": 100, "Or": 10}
    cost = {"Fer": 40, "Or": 20}
    assert cargo(stocks, 110, cost, reserve=True) == {"Fer": 60}
    assert cargo(stocks, 110, cost, reserve=False) == stocks
    assert cargo(stocks, 55, cost, reserve=False) == {"Fer": 50, "Or": 5}


def test_departure() -> None:
    assert combat_departure(NOW, ON, ON, bot_on=True, threatened=False, manual=False) is None
    assert combat_departure(NOW, ON, ON, bot_on=True, threatened=True, manual=False) == "attaque"
    assert combat_departure(NOW, ON, ON, bot_on=True, threatened=False, manual=True) == "manuel"
    assert combat_departure(NOW, ON, DEFAULT_SETTINGS, bot_on=True, threatened=False, manual=False) == "automatique"
    assert combat_departure(NOW, ON, DEFAULT_SETTINGS, bot_on=False, threatened=True, manual=False) is None


def test_manual_flight(game_client, game) -> None:
    c = game_client
    names = ["8-50-Concorde", "6-79-Egide"]
    planets = c.post("/api/planets/scan").json()
    assert planets["planets"], planets
    data = {"planets": names, "combat": [">Lentus"], "carriers": [], "minutes": 120, "play": {"days": {}}}
    assert c.put("/api/fleet-save", json=data).status_code == 422
    scan = c.post("/api/transport/scan", json={"planets": [names[0]]}).json()
    assert not scan["error"], scan
    res = c.put("/api/fleet-save", json=data)
    assert res.status_code == 200, res.text
    result = c.post("/api/fleet-save/departure", json={"origin": names[0], "settings": data})
    flights = [a for a in game.actions() if a["kind"] == "deployment"]
    assert len(flights) == 1, result.text
    assert flights[0]["target"] == names[1]
    assert int(flights[0]["units"][">Lentus"]) == 2
    assert sum(flights[0]["cargo"].values()) == 1
    assert "en vol" in result.json()["message"]


@pytest.mark.parametrize("via_alert", [True, False])
def test_attack_during_play(game_client, game, monkeypatch, via_alert: bool) -> None:
    from tests.test_attack_alert import _attack
    from app.fleet_save_settings import SaveSettings
    from app.planning import DAYS

    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    slots = [{"start": "00:00", "end": "12:00"}, {"start": "12:00", "end": "00:00"}]
    bot.fleet_save.config.replace(SaveSettings(planets=["8-50-Concorde", "6-79-Egide"], combat=[">Lentus"],
                                              carriers=[], minutes=120, play={"days": dict.fromkeys(DAYS, slots)}))
    bot.scheduler.store.update("fleet_save", {"enabled": True, "min_minutes": 1, "max_minutes": 2})
    monkeypatch.setattr(bot.scheduler, "_on", True)
    game.set_movements([{**_attack(), "type": "Sonde"}])
    assert "créneau" in c.portal.call(bot.fleet_save.run_pass)
    assert not game.actions()
    game.set_movements([_attack()])
    if via_alert:
        from unittest.mock import AsyncMock

        read = AsyncMock(wraps=bot.attack_alert._read)
        monkeypatch.setattr(bot.attack_alert, "_read", read)
        monkeypatch.setattr(bot.target(), "on_alert", AsyncMock(return_value=True))
        c.portal.call(bot.attack_alert.run_pass)
        read.assert_awaited_once()
        bot.on_alert.assert_awaited_once()
    else:
        summary = c.portal.call(bot.fleet_save.run_pass)
        assert "en vol (attaque)" in summary, summary
    assert [a["planet"] for a in game.actions() if a["kind"] == "deployment"] == ["6-79-Egide"]


@pytest.mark.parametrize("full_queue", [False, True])
def test_build_then_fly(game_client, game, full_queue: bool) -> None:
    from app.fleet_save_settings import SaveSettings

    game.reset(queue_seconds=3600)
    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    if full_queue:
        # Sur le jeu, les coûts restent visibles quand « File pleine » remplace « Améliorer ».
        c.portal.call(bot._page.add_init_script, """
            new MutationObserver(() => {
                if (!document.querySelector('.queue')) return;
                for (const button of document.querySelectorAll('button.act')) {
                    if (button.textContent === 'Améliorer') button.textContent = 'File pleine';
                }
            }).observe(document, {subtree: true, childList: true});
        """)
    origin = "6-79-Egide"
    bot.fleet_save.config.replace(SaveSettings(planets=[origin, "8-50-Concorde"], combat=[],
                                              carriers=["Testo Civil Transpo Destroy Def"], minutes=120, play={}))
    bot.scheduler.store.update("constructions", {"enabled": True, "min_minutes": 1, "max_minutes": 2})
    queue = [{"building": "mine-de-fer", "level": 41}, {"building": "extracteur-de-cristal", "level": 39}]
    assert c.put("/api/constructions", json={"planets": [origin], "queue": queue}).status_code == 200
    summary = c.portal.call(bot.fleet_save.run_pass, origin)
    assert "en vol" in summary, summary
    build, flight = game.actions()
    assert build["kind"] == "building"
    assert flight["kind"] == "deployment"
    assert flight["cargo"]["Fer"] == 4121000000 - 201765000 - 71739000
    assert flight["cargo"]["Cristal"] == 3201000000 - 50441000 - 35869000
    assert flight["cargo"]["Éther"] == 942839000


def test_settings_page(ui) -> None:
    page, errors, app = ui
    page.click("#scan-run")
    page.wait_for_function("document.querySelectorAll('#scan-list tr').length === 4", timeout=10000)
    page.click("#tab-fleet-save")
    page.wait_for_selector("#fs-a option", state="attached", timeout=6000)
    page.click("#fs-scan")
    page.locator("#fs-ships select").first.select_option("combat", timeout=40000)
    page.fill("#fs-min", "45")
    page.click("#fs-save")
    page.wait_for_function("document.querySelector('#fs-status').textContent.includes('enregistrés')", timeout=6000)
    page.reload()
    page.wait_for_function("document.querySelector('#fs-min').value === '45'", timeout=6000)
    assert page.locator("#fs-ships select").first.input_value() == "combat"
    assert not errors


def test_auto_and_blocked_target(game_client, game, monkeypatch) -> None:
    from app.fleet_save_settings import SaveSettings

    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    names = ["8-50-Concorde", "6-79-Egide"]
    bot.fleet_save.config.replace(SaveSettings(planets=names, combat=[">Lentus"], carriers=[], minutes=120, play={}))
    bot.scheduler.store.update("fleet_save", {"enabled": True, "min_minutes": 1, "max_minutes": 2})
    assert "pause" in c.portal.call(bot.fleet_save.run_pass)
    assert not game.actions()
    monkeypatch.setattr(bot.scheduler, "_on", True)
    game.set_movements([])
    game.set_room(names[0], Fer=0, Cristal=0, Éther=0)
    summary = c.portal.call(bot.fleet_save.run_pass)
    assert "automatique" in summary and "bloqué" in summary, summary
    assert "entrepôt plein" in summary and "saisi" in summary, summary
    assert [a["planet"] for a in game.actions() if a["kind"] == "deployment"] == [names[0]]


def test_settings_survive_restart_and_invalid_data_stops_departures(tmp_path) -> None:
    from app.fleet_save_settings import SaveSettings, SaveStore

    store = SaveStore(str(tmp_path))
    settings = SaveSettings(planets=["A", "B"], combat=["Lentus"], carriers=["Fret"], minutes=30, play=ON)
    store.replace(settings)
    assert SaveStore(str(tmp_path)).settings == settings
    store.path.write_text("{}", encoding="utf-8")
    restarted = SaveStore(str(tmp_path))
    assert restarted.settings is None and restarted.error


def test_reject_duplicate_roles_or_same_destination() -> None:
    from app.fleet_save_settings import SaveSettings

    with pytest.raises(ValueError):
        SaveSettings(planets=["A", "A"], combat=["Lentus"], carriers=[], minutes=30, play=ON)
    with pytest.raises(ValueError):
        SaveSettings(planets=["A", "B"], combat=["Lentus"], carriers=["Lentus"], minutes=30, play=ON)


def delay_first_fuel_check(bot, monkeypatch) -> None:
    # Simuler un coût encore absent au premier contrôle, puis visible sur le bouton grisé.
    from app.fleet_save_pass import FUEL_FULL_JS

    evaluate = bot._page.evaluate
    pending = True

    async def delayed(expression: str, *args, **kwargs):
        nonlocal pending
        if expression == FUEL_FULL_JS and pending:
            pending = False
            return False
        return await evaluate(expression, *args, **kwargs)

    monkeypatch.setattr(bot._page, "evaluate", delayed)


@pytest.mark.parametrize("fuel,attack", [(27, False), (296, False), (297, False), (27, True), (275, False)])
def test_fuel_space(game_client, game, monkeypatch, fuel: int, attack: bool) -> None:
    """Kael affiche 297 m³ libres puis bloque le départ si le carburant ne tient plus."""
    from app.fleet_save_settings import SaveSettings

    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    origin = "8-50-Concorde"
    bot.fleet_save.config.replace(SaveSettings(planets=[origin, "6-79-Egide"], combat=[],
                                              carriers=[">Lentus"], minutes=120, play={}))
    # Le coût est simulé. Le message et l'espace libre viennent du relevé de Kael.
    c.portal.call(bot._page.add_init_script, """
        new MutationObserver(() => {
            const go = document.querySelector('#raid-launch-btn');
            if (!go || go.dataset.checked) return;
            go.dataset.checked = '1';
            const free = [...document.querySelectorAll('main span')].find(e => e.textContent.startsWith('Espace libre'));
            if (!free) return;
            const used = [...document.querySelectorAll('input.cargo')].reduce((n, e) => n + Number(e.value), 0);
            free.textContent = 'Espace libre : ' + (297 - used) + ' m³';
            if (used + FUEL > 297) {
                go.disabled = true;
                const msg = document.createElement('div');
                msg.textContent = 'SOUTE INSUFFISANTE POUR LE CARBURANT.';
                go.before(msg);
            }
        }).observe(document, {subtree: true, childList: true});
    """.replace("FUEL", str(fuel)))
    if fuel == 275:
        delay_first_fuel_check(bot, monkeypatch)
    if attack:
        from tests.test_attack_alert import _attack

        bot.scheduler.store.update("fleet_save", {"enabled": True, "min_minutes": 1, "max_minutes": 2})
        monkeypatch.setattr(bot.scheduler, "_on", True)
        game.set_movements([_attack()])
        summary = c.portal.call(bot.fleet_save.run_pass)
        assert "en vol (attaque)" in summary, summary
        flight, = game.actions()
        assert 0 < sum(flight["cargo"].values()) <= 297 // 2
        return
    summary = c.portal.call(bot.fleet_save.run_pass, origin)
    if fuel == 297:
        assert "carburant" in summary and not game.actions(), summary
    else:
        assert "en vol" in summary, summary
        flight, = game.actions()
        assert sum(flight["cargo"].values()) == 297 - fuel


@pytest.mark.parametrize("disabled", [True, False])
def test_refused_or_changed_cargo(game_client, game, disabled: bool) -> None:
    """Le jeu refuse le vol ou plafonne la saisie sans désactiver le bouton."""
    from app.fleet_save_settings import SaveSettings

    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    names = ["8-50-Concorde", "6-79-Egide"]
    bot.fleet_save.config.replace(SaveSettings(planets=names, combat=[], carriers=[">Lentus"],
                                              minutes=120, play={}))
    c.portal.call(bot._page.add_init_script, """
        new MutationObserver(() => {
            const go = document.querySelector('#raid-launch-btn');
            if (!go || go.dataset.checked) return;
            go.dataset.checked = '1';
            if (DISABLED) {
                go.disabled = true;
                go.title = 'Équipage insuffisant';
            } else {
                const fer = document.querySelector('input[aria-label="Cargaison : Fer"]');
                if (fer && Number(fer.value)) fer.value = '7';
            }
        }).observe(document, {subtree: true, childList: true});
    """.replace("DISABLED", str(disabled).lower()))
    summary = c.portal.call(bot.fleet_save.run_pass, names[0])
    assert not game.actions(), summary
    assert "demandé" in summary and "saisi" in summary, summary
    if disabled:
        assert "Équipage insuffisant" in summary, summary
    else:
        assert "modifiée" in summary and "Fer 7" in summary, summary


@pytest.mark.parametrize("mode", ["kael", "repeated", "increase"])
def test_kael_cargo_clamped(game_client, game, mode: str) -> None:
    """Reproduit la saisie 40/27/229 relue 23/0/229 sur Kael sans avertissement."""
    from app.fleet_save_settings import SaveSettings

    game.set_stocks(0, Fer=40, Cristal=27, Éther=229)
    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    names = ["8-50-Concorde", "6-79-Egide"]
    bot.fleet_save.config.replace(SaveSettings(planets=names, combat=[], carriers=[">Lentus"],
                                              minutes=120, play={}))
    c.portal.call(bot._page.add_init_script, """
        document.addEventListener('input', event => {
            const field = event.target;
            if (field.dataset.r !== 'Éther') return;
            if ('MODE' === 'repeated' && Number(field.value) > 20) {
                field.value = '20';
                window.clamped = true;
                return;
            }
            if (field.value !== '229') return;
            const fer = document.querySelector('[data-r="Fer"]');
            const cristal = document.querySelector('[data-r="Cristal"]');
            if (fer.value !== '40' || cristal.value !== '27') return;
            ui.form.cargo.Fer = 'MODE' === 'increase' ? '41' : '23';
            ui.form.cargo.Cristal = '';
            window.clamped = true;
        }, true);
    """.replace("MODE", mode))
    summary = c.portal.call(bot.fleet_save.run_pass, names[0])
    assert c.portal.call(bot._page.evaluate, "Boolean(window.clamped)"), summary
    if mode == "increase":
        assert "modifiée" in summary and not game.actions(), summary
        return
    assert "en vol" in summary, summary
    flight, = game.actions()
    if mode == "repeated":
        assert sum(flight["cargo"].values()) == 18 and flight["cargo"]["Éther"] <= 20
    else:
        assert flight["cargo"] == {"Fer": 20, "Cristal": 14, "Éther": 114}


@pytest.mark.parametrize("new_flight", [True, False])
def test_confirmation_by_sensors(game_client, game, monkeypatch, new_flight: bool) -> None:
    """Compteur figé, débit invisible, déploiement identique déjà présent et autre destination."""
    from app.fleet_save_settings import SaveSettings
    from tests.mock_game import _movement

    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    names = ["8-50-Concorde", "6-79-Egide"]
    bot.fleet_save.config.replace(SaveSettings(planets=names, combat=[">Lentus"], carriers=[],
                                              minutes=120, play={}))
    origin = (names[0], "Z25 95 16", "KameGrazi")
    target = (names[1], "M69 38 06", "KameGrazi")
    existing = dict(_movement("Déploiement", origin, target), units="2 U")
    other = dict(_movement("Déploiement", origin, ("Strate", "R59 75 43", "KameGrazi")), units="2 U")
    game.set_movements([existing])
    monkeypatch.setattr("app.fleet_save_pass.MISSIONS_COUNT_JS", "() => [4, 29]")

    async def invisible_debit(*args) -> bool:
        cards = [existing, other]
        if new_flight:
            cards.append(dict(existing, late_ms=600, countdown="13:08:10"))
        game.set_movements(cards)
        return False

    monkeypatch.setattr(bot.fleet_save, "_stock_debited", invisible_debit)
    summary = c.portal.call(bot.fleet_save.run_pass, names[0])
    if new_flight:
        assert "en vol" in summary and not bot.fleet_save.uncertain, summary
    else:
        assert "non confirmé" in summary, summary
        assert "incertain" in c.portal.call(bot.fleet_save.run_pass, names[0])
    assert len(game.actions()) == 1


def test_kael_deployment_identity() -> None:
    from app.fleet_save import new_deployment

    origin, target = "K64 87 14", "O23 81 72"
    card = {"kind": "Déploiement", "origin": {"coords": origin}, "destination": {"coords": target},
            "units": "", "text": "DéploiementFlotte·1 UArrivée: 07:21:38"}
    assert new_deployment([], [card], origin, target, 1)
    assert not new_deployment([], [card], origin, target, 2)
    assert not new_deployment([], [card], target, origin, 1)
    assert not new_deployment([], [card, card], origin, target, 1)
    assert not new_deployment([], [dict(card, kind="Retour")], origin, target, 1)
    assert not new_deployment([], [dict(card, kind="Transport")], origin, target, 1)
    assert not new_deployment([], [dict(card, text="")], origin, target, 1)


@pytest.mark.parametrize("change", ["Transport", "Piliers", "ambigu"])
def test_mission_changed_before_launch(game_client, game, monkeypatch, change: str) -> None:
    """Même avec une cible et une soute valides, le dernier contrôle doit bloquer le clic."""
    from app.fleet_save_settings import SaveSettings

    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    names = ["8-50-Concorde", "6-79-Egide"]
    bot.fleet_save.config.replace(SaveSettings(planets=names, combat=[">Lentus"], carriers=[],
                                              minutes=120, play={}))
    verify = bot.fleet_save._verify_form

    async def switch(counts: dict, sent: dict) -> None:
        await verify(counts, sent)
        await bot._page.evaluate("""change => {
            const cls = change === 'Piliers' ? '.operations-vector' : '.operations-mission';
            if (change !== 'ambigu') document.querySelector(cls + '.selected').classList.remove('selected');
            const target = change === 'Piliers' ? '.way[data-way="Piliers"]' : '.mission[data-m="TRANSPORT"]';
            document.querySelector(target).classList.add('selected');
        }""", change)

    monkeypatch.setattr(bot.fleet_save, "_verify_form", switch)
    summary = c.portal.call(bot.fleet_save.run_pass, names[0])
    assert "Déploiement non confirmée" in summary, summary
    assert not game.actions() and not bot.fleet_save.uncertain


@pytest.mark.parametrize("blocked", [True, False])
def test_deployment_toolbar(game_client, game, blocked: bool) -> None:
    """Kael garde le formulaire Transport masqué avant celui du déploiement."""
    from app.fleet_save_settings import SaveSettings

    c = game_client
    bot = c.app.state.bot
    c.post("/api/planets/scan")
    names = ["8-50-Concorde", "6-79-Egide"]
    bot.fleet_save.config.replace(SaveSettings(planets=names, combat=[">Lentus"], carriers=[],
                                              minutes=120, play={}))
    c.portal.call(bot._page.add_init_script, """
        new MutationObserver(() => {
            const option = document.querySelector('.mission[data-m="DEPLOY"]');
            if (!option) return;
            if (BLOCKED) option.disabled = true;
            const main = document.querySelector('main');
            if (!option.classList.contains('selected') || main.querySelector('.hidden-transport')) return;
            main.insertAdjacentHTML('afterbegin', '<div hidden class="hidden-transport">' +
                '<input aria-label="Quantité >Lentus"><input aria-label="Cargaison : Fer">' +
                '<button id="raid-launch-btn">Transport</button></div>');
        }).observe(document, {subtree: true, childList: true});
    """.replace("BLOCKED", str(blocked).lower()))
    summary = c.portal.call(bot.fleet_save.run_pass, names[0])
    if blocked:
        assert "Déploiement indisponible" in summary and not game.actions(), summary
    else:
        assert [a["kind"] for a in game.actions()] == ["deployment"], summary

import os
import socket
import threading
import time
from dataclasses import replace

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.mock_game import create_mock_game
from tests.mock_site import create_mock_site

# Chromium déjà présent dans l'environnement de développement ; sinon Playwright utilise le sien.
_DEFAULT_CHROMIUM = "/opt/pw-browsers/chromium"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def mock_url():
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_mock_site(), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def settings(mock_url):
    chromium = os.environ.get("CHROMIUM_PATH") or (
        _DEFAULT_CHROMIUM if os.path.exists(_DEFAULT_CHROMIUM) else None
    )
    return Settings(
        login_url=mock_url,
        login_timeout=10.0,
        no_sandbox=True,
        chromium_path=chromium,
        screenshot_interval=0.1,
        human_mode=False,  # pas de délais artificiels dans les tests (voir test_human.py)
        data_dir=None,
        poll_seconds=0.3,
        feature_min_minutes=0.01,
        feature_gap_min=0.0,
        feature_gap_max=0.0,
        scheduler_tick=0.05,
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def make_client(settings):
    def factory(**overrides):
        return TestClient(create_app(replace(settings, **overrides)))

    return factory


class GameHandle:
    """Pilote le faux jeu depuis les tests (réinitialisation, actions reçues)."""

    def __init__(self, url: str) -> None:
        self.url = url

    def reset(self, **patch) -> None:
        httpx.post(self.url + "/api/_reset", json=patch, timeout=5).raise_for_status()

    def complete(self) -> None:
        httpx.post(self.url + "/api/_complete", timeout=5).raise_for_status()

    def set_stocks(self, index: int, **stocks) -> None:
        httpx.post(self.url + "/api/_stocks", json={"index": index, "stocks": stocks}, timeout=5).raise_for_status()

    def set_caps(self, index: int, **caps) -> None:
        httpx.post(self.url + "/api/_caps", json={"index": index, "caps": caps}, timeout=5).raise_for_status()

    def set_prod(self, index: int, name: str, **values) -> None:
        httpx.post(self.url + "/api/_prod", json={"index": index, "name": name, **values}, timeout=5).raise_for_status()

    def set_exp(self, **values) -> None:
        httpx.post(self.url + "/api/_exp", json=values, timeout=5).raise_for_status()

    def set_mine(self, **values) -> None:
        httpx.post(self.url + "/api/_mine", json=values, timeout=5).raise_for_status()

    def set_alliance(self, **values) -> None:
        httpx.post(self.url + "/api/_alliance", json=values, timeout=5).raise_for_status()

    def set_daily(self, cards: list[dict], pool: list[str] | None = None, accepted: int = 0, rerolls: int = 0) -> None:
        """Quêtes quotidiennes du faux jeu : cartes {title, status, progress, goal, xp?, echos?, hours?} et titres tirés à chaque actualisation."""
        httpx.post(self.url + "/api/_daily", json={"cards": cards, "pool": pool or [], "accepted": accepted, "rerolls": rerolls}, timeout=5).raise_for_status()

    def set_bonus(self, available: bool) -> None:
        httpx.post(self.url + "/api/_bonus", json={"available": available}, timeout=5).raise_for_status()

    def set_ruins(self, **values) -> None:
        """Active l'événement du faux jeu : ruins, recyclers, recycle_travel, recycle_blocked, wave_popup, ruins_rules."""
        httpx.post(self.url + "/api/_ruins", json=values, timeout=5).raise_for_status()

    def set_foundry(self, **values) -> None:
        """Attaques groupées affichées dans Opérations (`ops` : {target, address, in_s, resolving}), `debris_delay_s`, `skew`, `recyclers`."""
        httpx.post(self.url + "/api/_foundry", json=values, timeout=5).raise_for_status()

    def set_errants(self, rows: list[dict], expire: bool | str = False) -> None:
        """Errants de la carte du faux jeu : {owner, faction, planet, address, points} ; `expire` : « consultation expirée » au premier affichage (`"retour"` : aussi à chaque retour sur « Secteurs »)."""
        httpx.post(self.url + "/api/_errants", json={"rows": rows, "expire": expire}, timeout=5).raise_for_status()

    def set_account(self, **values) -> None:
        """Page « Vue d'ensemble » du faux jeu : points, rank, players ; hidden=True fait disparaître le panneau."""
        httpx.post(self.url + "/api/_account", json=values, timeout=5).raise_for_status()

    def set_hack(self, **values) -> None:
        httpx.post(self.url + "/api/_hack", json=values, timeout=5).raise_for_status()

    def set_room(self, planet: str, **room: int) -> None:
        """Place restante des entrepôts de `planet` (par ressource) : au-delà, le jeu affiche « ne peut pas accueillir »."""
        httpx.post(self.url + "/api/_room", json={"planet": planet, "room": room}, timeout=5).raise_for_status()

    def set_pillars(self, **values) -> None:
        httpx.post(self.url + "/api/_pillars", json=values, timeout=5).raise_for_status()

    def set_exc(self, **values) -> None:
        httpx.post(self.url + "/api/_exc", json=values, timeout=5).raise_for_status()

    def set_runtime_events(self, entries: list[dict]) -> None:
        httpx.post(self.url + "/api/_runtime_events", json={"entries": entries}, timeout=5).raise_for_status()

    def set_recall(self, **values) -> None:
        httpx.post(self.url + "/api/_recall", json=values, timeout=5).raise_for_status()

    def set_movements(self, movements: list[dict]) -> None:
        httpx.post(self.url + "/api/_movements", json={"movements": movements}, timeout=5).raise_for_status()

    def set_galaxy(self, rows: list[dict]) -> None:
        httpx.post(self.url + "/api/_galaxy", json={"rows": rows}, timeout=5).raise_for_status()

    def logout(self) -> None:
        httpx.post(self.url + "/api/_logout", timeout=5).raise_for_status()

    def info(self) -> dict:
        return httpx.get(self.url + "/api/_info", timeout=5).json()

    def actions(self) -> list[dict]:
        return httpx.get(self.url + "/api/_actions", timeout=5).json()


@pytest.fixture(scope="session")
def game_server():
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_mock_game(), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield GameHandle(f"http://127.0.0.1:{port}")
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def game(game_server):
    game_server.reset()
    return game_server


@pytest.fixture
def game_client(settings, game):
    """Bot déjà « connecté » et placé sur une page du faux jeu."""
    from app.bot import State

    with TestClient(create_app(replace(settings, login_url=game.url + "/game/asterion/buildings"))) as c:
        bot = c.app.state.bot
        c.portal.call(bot.ensure_started)
        bot._set(State.LOGGED_IN, "test")
        yield c


@pytest.fixture
def world_client(settings, game):
    """Bot qui démarre sur la page de connexion d'un faux site complet (connexion → univers → partie)."""
    game.reset(require_auth=True)
    with TestClient(create_app(replace(settings, login_url=game.url + "/", login_timeout=15.0))) as c:
        c.portal.call(c.app.state.bot.ensure_started)
        yield c

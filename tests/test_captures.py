"""Captures d'écran automatiques des erreurs (GRAZI-211) : une image à chaque avertissement ou erreur dans une partie, jamais sur
l'écran de connexion, jamais en rafale, nombre borné. Tests sans navigateur : la page est une fausse page qui rend une image."""

import asyncio

import pytest
from dataclasses import replace
from fastapi.testclient import TestClient

from app import captures
from app.bot import BotSession
from app.captures import ErrorCaptures
from app.config import Settings
from app.instance_manager import InstanceManager
from app.instances import instance_dir
from app.main import create_app

GAME_URL = "https://aleryos.com/game/kael/galaxy"
ENTRY = {"ts": "18:04:32", "level": "warn", "msg": "Sondage des Errants : la page Galaxie ne s'affiche pas.", "feature": "errant_probe"}


class FakePage:
    def __init__(self, url: str = GAME_URL, fail: bool = False) -> None:
        self.url, self.fail, self.shots = url, fail, 0

    def is_closed(self) -> bool:
        return False

    async def screenshot(self, **_options) -> bytes:
        if self.fail:
            raise RuntimeError("page fermée")
        self.shots += 1
        return b"\xff\xd8jpeg\xff\xd9"


def _take(store: ErrorCaptures, page: FakePage | None = None, entry: dict | None = None) -> str | None:
    return asyncio.run(store.take(page or FakePage(), entry or ENTRY, "aleryos.com/game/kael/galaxy"))


def test_a_capture_keeps_the_image_and_what_the_log_said(tmp_path):
    store = ErrorCaptures(str(tmp_path))
    name = _take(store)
    assert name is not None and name.endswith(".jpg")
    [entry] = store.entries()
    assert entry == {"name": name, "ts": "18:04:32", "level": "warn", "msg": ENTRY["msg"], "feature": "errant_probe",
                     "page": "aleryos.com/game/kael/galaxy"}
    assert open(store.path(name), "rb").read().startswith(b"\xff\xd8")


def test_only_warnings_and_errors_in_a_game_page_trigger_a_capture(tmp_path):
    store = ErrorCaptures(str(tmp_path))
    assert store.wanted("warn", GAME_URL) and store.wanted("error", GAME_URL)
    assert not store.wanted("info", GAME_URL)
    assert not store.wanted("error", "https://aleryos.com/login")  # l'identifiant saisi serait visible
    assert not store.wanted("error", "about:blank")


def test_no_data_folder_means_no_capture():
    store = ErrorCaptures(None)
    assert not store.enabled and not store.wanted("error", GAME_URL)
    assert _take(store) is None and store.entries() == []


def test_two_captures_are_never_taken_in_a_burst(tmp_path):
    store = ErrorCaptures(str(tmp_path))
    assert _take(store) is not None
    assert not store.wanted("error", GAME_URL)  # tout juste prise : on laisse reposer
    store._last -= captures.MIN_INTERVAL
    assert store.wanted("error", GAME_URL)


def test_a_failing_screenshot_is_silent_and_leaves_no_file(tmp_path):
    store = ErrorCaptures(str(tmp_path))
    assert _take(store, FakePage(fail=True)) is None
    assert store.entries() == []
    assert store.wanted("error", GAME_URL)  # pas de repos après un échec : le prochain avertissement retente


def test_only_the_most_recent_captures_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(captures, "MAX_CAPTURES", 3)
    store = ErrorCaptures(str(tmp_path))
    names = []
    for i in range(5):
        store._last = 0.0
        monkeypatch.setattr(store, "_next_name", lambda i=i: f"20261208-18000{i}-0{i}.jpg")
        names.append(_take(store))
    assert [e["name"] for e in store.entries()] == names[:1:-1]  # les trois dernières, la plus récente d'abord
    assert sorted(p.name for p in tmp_path.joinpath("captures").iterdir()) == sorted(
        n + s for n in (x[:-4] for x in names[2:]) for s in (".jpg", ".json"))


def test_the_image_path_only_accepts_a_capture_name(tmp_path):
    store = ErrorCaptures(str(tmp_path))
    name = _take(store)
    assert store.path(name) is not None
    for bad in ("../secret.jpg", "x.json", "20261208-180000-00.jpg.bak", "..", "captures"):
        assert store.path(bad) is None


def test_clear_removes_images_and_texts(tmp_path):
    store = ErrorCaptures(str(tmp_path))
    _take(store)
    assert store.clear() == 1
    assert store.entries() == [] and list(tmp_path.joinpath("captures").iterdir()) == []


# ------------------------------------------------------------------ branchement sur le journal du bot
def _session(tmp_path, page: FakePage) -> BotSession:
    bot = BotSession(Settings(data_dir=str(tmp_path)))
    bot._page = page
    return bot


def test_a_warning_in_the_log_takes_a_capture_but_an_info_does_not(tmp_path):
    async def scenario() -> list[dict]:
        page = FakePage()
        bot = _session(tmp_path, page)
        bot.log("Tout va bien.")
        bot.log("Sondage des Errants : la page Galaxie ne s'affiche pas.", "warn", event=True)
        await asyncio.gather(*list(bot._tasks))
        return bot.captures.entries()

    [entry] = asyncio.run(scenario())
    assert entry["level"] == "warn" and "Galaxie" in entry["msg"] and entry["page"] == "aleryos.com/game/kael/galaxy"


def test_nothing_is_captured_on_the_login_page(tmp_path):
    async def scenario() -> tuple[list[dict], int]:
        page = FakePage(url="https://aleryos.com/login")
        bot = _session(tmp_path, page)
        bot.log("Connexion sans résultat.", "error")
        await asyncio.gather(*list(bot._tasks))
        return bot.captures.entries(), page.shots

    entries, shots = asyncio.run(scenario())
    assert entries == [] and shots == 0


def test_logging_outside_the_event_loop_does_not_fail(tmp_path):
    bot = _session(tmp_path, FakePage())
    bot.log("Arrêt.", "error")  # pas de boucle : aucune capture, aucune exception
    assert bot.captures.entries() == []


# ------------------------------------------------------------------ routes
@pytest.fixture
def api(settings, tmp_path, monkeypatch):
    """Une instance « kael » démarrée sans Chromium ; ses captures vivent dans son propre dossier de données."""
    monkeypatch.setattr(InstanceManager, "_kick", staticmethod(lambda bot: None))
    with TestClient(create_app(replace(settings, data_dir=str(tmp_path)))) as client:
        created = client.post("/api/instances", json={"universe": "Kael"})
        assert created.status_code == 200, created.text
        instance = next(i["id"] for i in created.json()["instances"] if i["universe"] == "Kael")
        assert client.post(f"/api/instances/{instance}/start").status_code == 200
        yield client, f"/api/i/{instance}/captures", ErrorCaptures(instance_dir(str(tmp_path), instance))


def test_the_api_lists_serves_and_clears_captures(api):
    client, url, store = api
    assert client.get(url).json() == {"captures": []}
    name = _take(store)
    assert [c["name"] for c in client.get(url).json()["captures"]] == [name]
    image = client.get(f"{url}/{name}")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg" and image.content.startswith(b"\xff\xd8")
    assert client.get(f"{url}/20990101-000000-00.jpg").status_code == 404
    assert client.get(f"{url}/..%2Fsecret").status_code == 404
    assert client.delete(url, headers={"origin": "http://evil.example"}).status_code == 403
    assert client.delete(url).json() == {"removed": 1}
    assert client.get(url).json() == {"captures": []}

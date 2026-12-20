"""Relecture du scan d’équipage après recréation de l’application."""

import json
from unittest.mock import AsyncMock


def test_scan_survives_restart_per_instance(make_client, tmp_path, monkeypatch):
    instances = [{"id": name, "name": name, "autostart": True} for name in ("kael", "asterion")]
    (tmp_path / "instances.json").write_text(json.dumps({"instances": instances}), encoding="utf-8")
    models = [{"id": "cargo", "name": "Cargo", "crew": {"pilote": 2}}]
    first = make_client(data_dir=str(tmp_path))
    bot = first.app.state.manager.resolve("kael")
    monkeypatch.setattr(bot.supervisor, "game_blocker", lambda: None)
    monkeypatch.setattr(bot.api_engine, "scan_crew_models", AsyncMock(return_value=models))
    response = first.post("/api/i/kael/tools/crew/scan")
    assert response.status_code == 200
    first.close()

    restarted = make_client(data_dir=str(tmp_path))
    assert restarted.get("/api/i/kael/tools/crew").json() == {"models": models}
    assert restarted.get("/api/i/asterion/tools/crew").json() == {"models": None}
    restarted.close()

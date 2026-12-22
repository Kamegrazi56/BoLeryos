from pathlib import Path
from struct import unpack
from typing import Callable

from fastapi.testclient import TestClient


def test_logo_public(make_client: Callable[..., TestClient]) -> None:
    with make_client(ui_user="admin", ui_password="secret") as client:
        response = client.get("/logo.png")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.content == (Path(__file__).parents[1] / "design/favicon/favicon-512.png").read_bytes()
        assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert unpack(">II", response.content[16:24]) == (512, 512)
        head = client.head("/logo.png")
        assert head.status_code == 200 and not head.content
        assert head.headers["content-length"] == str(len(response.content))


def test_exception_limitee_au_logo(make_client: Callable[..., TestClient]) -> None:
    with make_client(ui_user="admin", ui_password="secret") as client:
        for path in ("/", "/api/status", "/static/favicon-32.png", "/logo.png/autre"):
            assert client.get(path).status_code == 401
        assert client.post("/logo.png").status_code == 401

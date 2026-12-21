"""Painel aberto à internet (Tailscale Funnel): limites do login e do que fica visível."""

import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from beach_referee.api import auth as auth_mod
from beach_referee.api.app import create_app
from beach_referee.api.auth import AuthError, AuthManager

NET = {"Tailscale-Funnel-Request": "?1"}


@pytest.fixture
def app(tmp_path):
    app = create_app(tmp_path, autoconnect_camera=False)
    yield app
    app.state.core.camera.disconnect()


def test_open_panel_is_closed_to_the_internet(app):
    with TestClient(app) as local:
        net = TestClient(app, headers=NET)
        assert local.get("/api/settings").status_code == 200
        assert net.get("/api/settings").status_code == 401
        assert net.put("/api/auth/password", json={"new": "senha-do-invasor"}).status_code == 401
        assert net.get("/openapi.json").status_code == 401
        for path in ("/api/ws", "/api/phone/ws"):
            with pytest.raises(WebSocketDisconnect), net.websocket_connect(path) as ws:
                ws.receive_json()


def test_internet_login_needs_long_panel_password_or_match_id(app):
    with TestClient(app) as local:
        local.post("/api/match", json={})
        local.put("/api/auth/password", json={"new": "curtinha"})
        local.put("/api/auth/match", json={"password": "quadra-um"})
        code = local.get("/api/auth/match").json()["code"]
        net = TestClient(app, headers=NET)
        assert net.post("/api/auth/login", json={"password": "curtinha"}).status_code == 403
        assert net.post("/api/auth/login", json={"password": "quadra-um", "code": code}).status_code == 200
        assert net.get("/api/match").status_code == 200
        assert net.get("/openapi.json").status_code == 401
        local.put("/api/auth/password", json={"current": "curtinha", "new": "uma senha bem comprida"})
        assert net.post("/api/auth/login", json={"password": "uma senha bem comprida"}).status_code == 200
        assert net.get("/api/settings").status_code == 200


def test_login_rejects_big_or_unsized_bodies_and_sends_headers(app):
    with TestClient(app) as c:
        app.state.core.auth.set_password("areia-quente")
        assert c.post("/api/auth/login", json={"password": "x" * 5000}).status_code == 413
        r = c.post("/api/auth/login", content=iter([b'{"password":"x"}']))
        assert r.status_code == 413
        assert c.get("/").headers["x-frame-options"] == "DENY"


def fast(monkeypatch, tmp_path):
    monkeypatch.setattr(auth_mod, "ITERATIONS", 10)
    a = AuthManager(tmp_path)
    a.set_password("areia-quente")
    return a


def test_ipv6_range_counts_as_one_client(monkeypatch, tmp_path):
    a = fast(monkeypatch, tmp_path)
    for i in range(5):
        with pytest.raises(AuthError):
            a.login(f"2001:db8:1:2::{i + 1}", "errada")
    with pytest.raises(AuthError, match="Muitas"):
        a.login("2001:db8:1:2:ffff::9", "areia-quente")
    assert a.login("2001:db8:1:3::1", "areia-quente")
    assert a._client_key("::ffff:1.2.3.4") == "1.2.3.4"


def test_many_addresses_together_are_limited(monkeypatch, tmp_path):
    a = fast(monkeypatch, tmp_path)
    token = a.login("9.9.9.9", "areia-quente")
    for i in range(auth_mod.MAX_FAILS_ALL):
        with pytest.raises(AuthError, match="Senha incorreta"):
            a.login(f"10.0.{i // 250}.{i % 250}", "errada")
    with pytest.raises(AuthError, match="Muitas tentativas erradas"):
        a.login("8.8.8.8", "areia-quente")
    assert a.check_token(token)  # quem já entrou continua


def test_parallel_guesses_do_not_pass_the_limit(monkeypatch, tmp_path):
    a = fast(monkeypatch, tmp_path)
    checked = []
    real = a.verify
    monkeypatch.setattr(a, "verify", lambda p: checked.append(p) or real(p))

    def go():
        with pytest.raises(AuthError):
            a.login("1.1.1.1", "errada")

    ts = [threading.Thread(target=go) for _ in range(30)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(checked) == auth_mod.MAX_FAILS

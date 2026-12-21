"""Contas de usuário: cadastro livre, o que cada conta alcança e a administração."""

import pytest
from fastapi.testclient import TestClient

from beach_referee.api import users as users_mod
from beach_referee.api.app import create_app

ADMIN = "areia-quente-demais"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(users_mod, "USER_ITERATIONS", 10)
    app = create_app(tmp_path, autoconnect_camera=False)
    app.state.core.auth.set_password(ADMIN)
    with TestClient(app):
        yield app


def admin(app):
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"password": ADMIN}).status_code == 200
    return c


def member(app, name, internet=True):
    c = TestClient(app, headers={"Tailscale-Funnel-Request": "?1"} if internet else {})
    r = c.post("/api/users/register", json={"username": name, "name": name.title(), "password": "senha-da-" + name})
    assert r.status_code == 200, r.text
    assert "password_hash" not in r.text and "secret" not in r.text
    return c


def test_register_login_and_password(app):
    ana = member(app, "ana")
    st = ana.get("/api/auth/status").json()
    assert st["scope"] == "user" and st["user"]["name"] == "Ana" and not st["in_match"]
    other = TestClient(app)
    new = {"username": "ANA", "name": "x", "password": "outra-senha"}
    assert other.post("/api/users/register", json=new).status_code == 422
    assert other.post("/api/users/register", json={**new, "username": "admin"}).status_code == 422
    assert other.post("/api/users/register", json={**new, "username": "bia", "password": "curta"}).status_code == 422
    assert other.post("/api/auth/login", json={"username": "ana", "password": "errada"}).status_code == 401
    assert other.post("/api/auth/login", json={"username": "ana", "password": ADMIN}).status_code == 401
    assert other.post("/api/auth/login", json={"username": "Ana", "password": "senha-da-ana"}).status_code == 200
    r = ana.put("/api/users/me/password", json={"current": "senha-da-ana", "new": "nova-senha-ana"})
    assert r.status_code == 200
    assert ana.get("/api/matches").status_code == 200
    assert other.get("/api/matches").status_code == 401  # a sessão antiga caiu


def test_account_cannot_reach_admin_routes(app):
    ana = member(app, "ana")
    uid = ana.get("/api/auth/status").json()["user"]["id"]
    ana.post("/api/match", json={})
    for method, path in [("GET", "/api/settings"), ("PUT", "/api/settings"), ("GET", "/api/users"),
                         ("PUT", "/api/users/registration"), ("PUT", f"/api/users/{uid}"),
                         ("DELETE", f"/api/users/{uid}"), ("PUT", "/api/auth/password"),
                         ("POST", "/api/auth/password/remove"), ("POST", "/api/camera/connect"),
                         ("PUT", "/api/referee/config"), ("GET", "/api/camera/config")]:
        assert ana.request(method, path, json={}).status_code == 403, path
    assert ana.get("/openapi.json").status_code == 401


def test_matches_are_private_to_their_owner(app):
    ana, bia = member(app, "ana"), member(app, "bia")
    m = ana.post("/api/match", json={"team_a": "Sol", "password": "quadra-um"}).json()
    assert ana.post("/api/match/point", json={"team": "A"}).status_code == 200
    code = ana.get("/api/auth/match").json()["code"]
    # outra conta não vê, não marca e não derruba
    assert bia.get("/api/match").json() is None
    assert bia.get("/api/matches").json() == []
    assert bia.get(f"/api/matches/{m['id']}").status_code == 404
    assert bia.get(f"/api/matches/{m['id']}/report.csv").status_code == 404
    assert bia.post("/api/match/point", json={"team": "B"}).status_code == 403
    assert bia.post("/api/match/end").status_code == 403
    assert bia.post("/api/match", json={}).status_code == 409
    # com ID e senha participa, mas não administra
    assert bia.post("/api/auth/login", json={"code": code, "password": "quadra-um"}).status_code == 200
    assert bia.get("/api/auth/status").json()["scope"] == "user"
    assert bia.post("/api/match/point", json={"team": "B"}).status_code == 200
    assert bia.post("/api/match/end").status_code == 403
    assert bia.put("/api/auth/match", json={"password": "tomei-tudo"}).status_code == 403
    # quem criou encerra; aí a outra pode criar a dela
    assert ana.post("/api/match/end").status_code == 200
    assert bia.post("/api/match", json={"team_a": "Mar"}).status_code == 200
    assert ana.get("/api/match").json() is None
    assert [x["id"] for x in ana.get("/api/matches").json()] == [m["id"]]
    assert ana.get(f"/api/matches/{m['id']}/report.csv").status_code == 200
    boss = admin(app)  # nem o administrador abre o histórico das contas
    assert boss.get("/api/matches").json() == []
    assert boss.get(f"/api/matches/{m['id']}").status_code == 404


def test_idle_match_can_be_replaced(app):
    ana, bia = member(app, "ana"), member(app, "bia")
    ana.post("/api/match", json={})
    app.state.core.match.updated_at = "2020-01-01T00:00:00+00:00"
    assert bia.post("/api/match", json={}).status_code == 200


def test_panel_password_is_not_revealed_to_accounts(app):
    ana = member(app, "ana")
    assert ana.post("/api/match", json={"password": ADMIN}).status_code == 200
    assert ana.put("/api/auth/match", json={"password": ADMIN}).status_code == 200
    assert admin(app).post("/api/match", json={"password": ADMIN}).status_code == 422


def test_admin_blocks_resets_and_closes_registration(app):
    ana, boss = member(app, "ana"), admin(app)
    uid = boss.get("/api/users").json()["users"][0]["id"]
    with ana.websocket_connect("/api/ws") as ws:
        assert ws.receive_json() == {"type": "match", "match": None, "version": 0}
        boss.put(f"/api/users/{uid}", json={"blocked": True})
        assert ws.receive()["code"] == 4401
    assert ana.get("/api/matches").status_code == 401
    login = {"username": "ana", "password": "senha-da-ana"}
    assert "bloqueada" in ana.post("/api/auth/login", json=login).json()["detail"]
    boss.put(f"/api/users/{uid}", json={"blocked": False, "password": "trocada-aqui"})
    assert ana.post("/api/auth/login", json=login).status_code == 401
    assert ana.post("/api/auth/login", json={**login, "password": "trocada-aqui"}).status_code == 200
    boss.put("/api/users/registration", json={"open": False})
    r = TestClient(app).post("/api/users/register", json={"username": "bia", "password": "senha-da-bia"})
    assert r.status_code == 422 and "fechado" in r.json()["detail"]
    boss.delete(f"/api/users/{uid}")
    assert ana.get("/api/matches").status_code == 401


def test_registration_has_a_limit_and_survives_restart(app, tmp_path):
    for i in range(users_mod.MAX_REGISTER_CLIENT):
        member(app, f"pessoa{i}")
    r = TestClient(app).post("/api/users/register", json={"username": "demais", "password": "senha-comprida"})
    assert r.status_code == 422 and "Muitos" in r.json()["detail"]
    again = users_mod.UserStore(tmp_path)
    assert len(again.list()) == users_mod.MAX_REGISTER_CLIENT and again.check("pessoa0", "senha-da-pessoa0")


def test_account_can_be_admin(app):
    ana, bia = member(app, "ana"), member(app, "bia")  # "senha-da-ana" tem 12 caracteres
    boss = TestClient(app, headers={"Tailscale-Funnel-Request": "?1"})
    assert boss.post("/api/auth/login", json={"username": "Lucaswenglarek", "password": ADMIN}).status_code == 200
    ids = {u["username"]: u["id"] for u in boss.get("/api/users").json()["users"]}
    assert ana.put(f"/api/users/{ids['ana']}", json={"admin": True}).status_code == 403
    bia.put("/api/users/me/password", json={"current": "senha-da-bia", "new": "curtinha"})
    r = boss.put(f"/api/users/{ids['bia']}", json={"admin": True})
    assert r.status_code == 422 and "12" in r.json()["detail"]
    assert boss.put(f"/api/users/{ids['ana']}", json={"admin": True}).status_code == 200
    st = ana.get("/api/auth/status").json()
    assert st["scope"] == "full" and st["user"]["admin"]
    assert ana.get("/api/settings").status_code == 200
    r = ana.put("/api/users/me/password", json={"current": "senha-da-ana", "new": "curtinha"})
    assert r.status_code == 422
    assert ana.post("/api/match", json={}).status_code == 200
    boss.put(f"/api/users/{ids['ana']}", json={"admin": False})
    assert ana.get("/api/settings").status_code == 403
    assert len(ana.get("/api/matches").json()) == 1  # a partida continua sendo dela


def test_old_account_learns_password_strength_on_login(app):
    member(app, "ana")
    users = app.state.core.auth.users
    u = users._users[users.list()[0]["id"]]
    del u["strong"]
    with pytest.raises(users_mod.UserError):
        users.set_admin(u["id"], True)
    assert users.check("ana", "senha-da-ana")
    users.set_admin(u["id"], True)


def test_admin_user_follows_panel_rules_on_the_internet(app):
    app.state.core.auth.set_password("curtinha")
    net = TestClient(app, headers={"Tailscale-Funnel-Request": "?1"})
    for name in ("", "lucaswenglarek", " Lucaswenglarek "):
        assert net.post("/api/auth/login", json={"username": name, "password": "curtinha"}).status_code == 403


def test_admin_name_is_reserved_but_an_older_account_still_enters(app, monkeypatch):
    new = {"username": "Lucaswenglarek", "password": "senha-da-conta"}
    c = TestClient(app)
    assert c.post("/api/users/register", json=new).status_code == 422
    with monkeypatch.context() as m:
        m.setattr(users_mod, "_RESERVED", set())
        assert c.post("/api/users/register", json=new).status_code == 200
    for password, scope in (("senha-da-conta", "user"), (ADMIN, "full")):
        assert c.post("/api/auth/login", json={**new, "password": password}).status_code == 200
        assert c.get("/api/auth/status").json()["scope"] == scope
    # senha do painel curta: pela internet só a conta entra
    app.state.core.auth.set_password("curtinha")
    net = TestClient(app, headers={"Tailscale-Funnel-Request": "?1"})
    assert net.post("/api/auth/login", json={**new, "password": "curtinha"}).status_code == 401
    assert net.post("/api/auth/login", json=new).status_code == 200

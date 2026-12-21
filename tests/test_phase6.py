"""Fase 6 (parte 1): senha do painel e replay do lance."""

from __future__ import annotations

import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from beach_referee.api.app import create_app
from beach_referee.api.auth import COOKIE, AuthError, AuthManager
from beach_referee.recording import ReplayBuffer


# ------------------------------------------------------------------- senha
def test_auth_manager_hash_token_and_rotation(tmp_path):
    a = AuthManager(tmp_path)
    assert not a.enabled and a.check_token(None)  # sem senha: aberto
    with pytest.raises(AuthError):
        a.set_password("123")
    a.set_password("areia-quente")
    raw = (tmp_path / "auth.json").read_text(encoding="utf-8")
    assert "areia-quente" not in raw  # só o hash
    assert a.verify("areia-quente") and not a.verify("errada")
    t = a.issue_token()
    assert a.check_token(t) and not a.check_token(None) and not a.check_token("1.2.3")
    assert not a.check_token(t[:-1] + ("0" if t[-1] != "0" else "1"))
    assert not a.check_token(a.issue_token(days=-1))  # expirado
    # reinício do servidor: a sessão continua valendo
    assert AuthManager(tmp_path).check_token(t)
    # troca de senha: sessões antigas caem
    a.set_password("outra-senha")
    assert not a.check_token(t)


def test_login_lockout_after_failures(tmp_path):
    a = AuthManager(tmp_path)
    a.set_password("areia-quente")
    for _ in range(4):
        with pytest.raises(AuthError, match="incorreta"):
            a.login("1.2.3.4", "x")
    with pytest.raises(AuthError, match="aguarde"):
        a.login("1.2.3.4", "x")
    with pytest.raises(AuthError, match="Muitas tentativas"):
        a.login("1.2.3.4", "areia-quente")  # bloqueado mesmo com a senha certa
    assert a.login("5.6.7.8", "areia-quente")  # outro endereço não é afetado


def test_session_cookie_is_secure_only_over_https(tmp_path):
    app = create_app(tmp_path, autoconnect_camera=False)
    app.state.core.auth.set_password("areia-quente")
    for base, secure in (("http://localhost:8000", False), ("https://quadra.exemplo.ts.net", True)):
        c = TestClient(app, base_url=base)
        r = c.post("/api/auth/login", json={"password": "areia-quente"})
        assert ("secure" in r.headers["set-cookie"].lower()) is secure
        assert c.get("/api/settings").status_code == 200


def test_api_requires_login_when_password_set(tmp_path):
    app = create_app(tmp_path, autoconnect_camera=False)
    with TestClient(app) as c:
        # sem senha: tudo aberto
        assert c.get("/api/settings").status_code == 200
        st = c.get("/api/auth/status").json()
        assert st == {"enabled": False, "updated_at": None, "logged_in": True, "scope": "full", "match_code": None,
                      "in_match": False, "owner": False, "user": None, "registration_open": False}
        r = c.put("/api/auth/password", json={"new": "curta"})
        assert r.status_code == 422
        r = c.put("/api/auth/password", json={"new": "areia-quente"})
        assert r.status_code == 200 and r.json()["enabled"]
        assert COOKIE in r.cookies  # quem definiu continua dentro
        assert c.get("/api/settings").status_code == 200
        assert "password" not in str(c.get("/api/settings").json())

    with TestClient(app) as anon:
        assert anon.get("/api/health").status_code == 200
        assert anon.get("/").status_code == 200  # a página de login carrega
        assert anon.get("/api/auth/status").json()["logged_in"] is False
        for path in ("/api/settings", "/api/match", "/api/camera/snapshot.jpg", "/api/replays",
                     "/api/validation/videos"):
            r = anon.get(path)
            assert r.status_code == 401 and r.json()["auth"] is True, path
        assert anon.post("/api/match/point", json={"team": "A"}).status_code == 401
        with pytest.raises(WebSocketDisconnect), anon.websocket_connect("/api/ws") as ws:
            ws.receive_json()
        assert anon.post("/api/auth/login", json={"password": "errada"}).status_code == 401
        assert anon.post("/api/auth/login", json={"password": "areia-quente"}).status_code == 200
        assert anon.get("/api/settings").status_code == 200
        with anon.websocket_connect("/api/ws") as ws:
            assert ws.receive_json()["type"] in ("match", "camera", "vision")
        # trocar exige a senha atual
        assert anon.put("/api/auth/password", json={"current": "x", "new": "nova-senha"}).status_code == 403
        assert anon.put("/api/auth/password", json={"current": "areia-quente", "new": "nova-senha"}).status_code == 200
        assert anon.post("/api/auth/logout").status_code == 200
        anon.cookies.clear()
        assert anon.get("/api/settings").status_code == 401
        anon.post("/api/auth/login", json={"password": "nova-senha"})
        assert anon.post("/api/auth/password/remove", json={"current": "errada"}).status_code == 403
        assert anon.post("/api/auth/password/remove", json={"current": "nova-senha"}).json()["enabled"] is False
        anon.cookies.clear()
        assert anon.get("/api/settings").status_code == 200  # aberto de novo


# ------------------------------------------------------------------ replay
def _img(n: int, w: int = 640, h: int = 360) -> np.ndarray:
    img = np.full((h, w, 3), 40, np.uint8)
    cv2.putText(img, str(n), (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 3)
    return img


def test_replay_buffer_cuts_around_contact(tmp_path):
    rb = ReplayBuffer(tmp_path, seconds=6, before_s=2, after_s=1, max_width=320)
    for n in range(150):  # 5 s a 30 fps
        rb.add_image(n, n / 30, _img(n))
        if n == 100:
            rid = rb.request(90, "teste", point=(320, 180))
            assert rb.get(rid)["ready"] is False  # espera os quadros de depois
    m = rb.get(rid)
    assert m["ready"] and m["size"] == [320, 180]
    seqs = [f[2] for f in m["frames"]]
    assert seqs[0] == 30 and seqs[-1] == 120 and m["frames"][m["center_index"]][2] == 90
    assert m["point"] == [160.0, 90.0]  # ponto escalado para o tamanho salvo
    jpg = rb.frame(rid, m["center_index"])
    assert cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR).shape == (180, 320, 3)
    assert rb.frame(rid, 999) is None
    video = rb.video(rid)
    cap = cv2.VideoCapture(str(video))
    assert int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == len(seqs)
    cap.release()
    assert rb.status()["buffered_s"] <= 6.0 and rb.list()[0]["id"] == rid


def test_replay_buffer_restarts_on_new_sequence_and_prunes(tmp_path):
    rb = ReplayBuffer(tmp_path, seconds=2, before_s=0.5, after_s=0.2, max_width=160, keep=3)
    for n in range(30):
        rb.add_image(n, n / 30, _img(n, 160, 90))
    rb.add_image(0, 5.0, _img(0, 160, 90))  # câmera trocada: sequência recomeça
    assert rb.status()["buffered_s"] == 0.0
    ids = []
    for k in range(5):
        base = 100 * (k + 1)
        for n in range(base, base + 20):
            rb.add_image(n, 10 + n / 30, _img(n, 160, 90))
        ids.append(rb.request(base + 10))
        for n in range(base + 20, base + 40):
            rb.add_image(n, 10 + n / 30, _img(n, 160, 90))
    assert len(list(tmp_path.glob("replay*.json"))) == 3
    assert rb.get(ids[0]) is None and rb.get(ids[-1])["ready"]


@pytest.mark.slow
def test_decision_gets_replay_in_live_app(tmp_path):
    """Partida ao vivo com a simulação: a decisão da arbitragem traz o vídeo do lance."""
    app = create_app(tmp_path)
    with TestClient(app) as c:
        st = app.state.core
        for _ in range(40):
            if c.get("/api/camera/status").json()["state"] == "connected":
                break
            time.sleep(0.25)
        corners = c.get("/api/camera/synthetic-corners").json()
        r = c.post("/api/court", json={"name": "sim", "image_size": corners["image_size"],
                                         "corners": corners["corners"]})
        assert r.status_code == 200, r.text
        assert c.post("/api/match", json={"team_a": "A", "team_b": "B"}).status_code == 200
        deadline = time.time() + 60
        rid = None
        while time.time() < deadline and rid is None:
            time.sleep(0.5)
            last = st.decisions[-1] if st.decisions else None
            if last and last.get("replay_id"):
                rid = last["replay_id"]
        assert rid, "nenhuma decisão em 60 s"
        for _ in range(20):
            m = c.get(f"/api/replays/{rid}").json()
            if m["ready"]:
                break
            time.sleep(0.5)
        assert m["ready"] and len(m["frames"]) > 60 and m["point"]
        assert c.get(f"/api/replays/{rid}/frame/{m['center_index']}").headers["content-type"] == "image/jpeg"
        pending = c.get("/api/match").json()["pending_reviews"]
        assert any((p.get("evidence") or {}).get("replay_id") == rid for p in pending)
        assert c.get("/api/replays/x/frame/0").status_code == 404
        assert c.post("/api/replays", json={}).status_code == 200

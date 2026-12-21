"""Celular como câmera (WebSocket) e gravação da partida inteira."""

import struct
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from beach_referee.api.app import create_app
from beach_referee.recording import MatchRecorder
from beach_referee.video.base import SourceError
from beach_referee.video.phone_source import PhoneHub, PhoneSource


def jpeg(v=128, w=320, h=180):
    return cv2.imencode(".jpg", np.full((h, w, 3), v, np.uint8))[1].tobytes()


def msg(ms, v=128):
    return struct.pack("<d", ms) + jpeg(v)


def wait_for(pred, timeout=6.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def app(tmp_path):
    app = create_app(tmp_path, autoconnect_camera=False)
    yield app
    app.state.core.camera.disconnect()


def test_source_keeps_phone_timing_and_ignores_network_jitter():
    hub = PhoneHub()
    src = PhoneSource(phone_hub=hub)
    with pytest.raises(SourceError, match="Esperando o celular"):
        src.open()
    tok = hub.attach()
    src.open()
    times = []
    for i, late in enumerate((0.0, 0.03, 0.0, 0.05)):
        time.sleep(late)
        assert hub.push(tok, 5000 + i * 33.0, jpeg())
        assert src.read().shape == (180, 320, 3)
        times.append(src.capture_time)
    assert np.allclose(np.diff(times), 0.033, atol=1e-6)
    hub.push(tok, 5010, jpeg())  # fora de ordem
    assert src.read() is None
    hub.push(tok, 6000, b"nao e jpeg")
    assert src.read() is None
    new = hub.attach()  # outro celular assume
    assert not hub.push(tok, 7000, jpeg())
    hub.detach(tok)
    assert hub.connected
    assert hub.push(new, 10, jpeg()) and src.read() is not None  # relógio novo não trava


def test_phone_ws_becomes_the_camera_and_records(app):
    with TestClient(app) as c:
        with c.websocket_connect("/api/phone/ws") as ws:
            assert ws.receive_json() == {"ready": True}
            assert c.get("/api/settings").json()["camera"]["kind"] == "phone"
            assert c.post("/api/phone/recording/start").json()["active"]
            for i in range(30):
                ws.send_bytes(msg(1000 + i * 33.4, i * 5))
                assert ws.receive_json() == {"ack": 1}
                time.sleep(0.01)
            assert wait_for(lambda: c.get("/api/camera/status").json()["resolution"] == [320, 180])
            assert wait_for(lambda: c.get("/api/phone/recording").json()["seconds"] >= 0.9)
        r = c.post("/api/phone/recording/stop").json()
        assert not r["active"] and r["error"] is None and len(r["files"]) == 1
        names = [v["name"] for v in c.get("/api/validation/videos").json()["videos"]]
        assert names == r["files"]


def test_phone_ws_requires_login_and_rejects_bad_frames(app):
    with TestClient(app) as c:
        app.state.core.auth.set_password("areia-quente")
        with pytest.raises(WebSocketDisconnect) as e, c.websocket_connect("/api/phone/ws") as ws:
            ws.receive_json()
        assert e.value.code == 4401
        assert c.get("/api/phone/recording").status_code == 401
        c.post("/api/auth/login", json={"password": "areia-quente"})
        with c.websocket_connect("/api/phone/ws") as ws:
            ws.receive_json()
            ws.send_bytes(b"123")
            with pytest.raises(WebSocketDisconnect) as e:
                ws.receive_json()
            assert e.value.code == 1009


def test_second_phone_takes_over(app):
    with TestClient(app) as c, c.websocket_connect("/api/phone/ws") as a:
        a.receive_json()
        with c.websocket_connect("/api/phone/ws") as b:
            b.receive_json()
            a.send_bytes(msg(1))
            with pytest.raises(WebSocketDisconnect) as e:
                a.receive_json()
            assert e.value.code == 4409
            b.send_bytes(msg(1))
            assert b.receive_json() == {"ack": 1}


def count_frames(path):
    cap, n = cv2.VideoCapture(str(path)), 0
    while cap.read()[0]:
        n += 1
    cap.release()
    return n


def test_recorder_fills_gaps_and_splits_files(tmp_path):
    rec = MatchRecorder(tmp_path, segment_s=1.0, fps=30)
    rec.start()

    def send(ts, w=160):
        for t in ts:
            rec.on_frame(SimpleNamespace(media_ts=t, timestamp=0.0, image=np.zeros((120, w, 3), np.uint8)))
            time.sleep(0.002)

    send(np.arange(15) / 15)  # 15 quadros/s: metade é preenchida
    send(10 + np.arange(60) / 30)  # salto grande: arquivo novo; 2 s: divide em dois
    send(12 + np.arange(5) / 30, w=200)  # mudou a resolução
    r = rec.stop()
    assert r["error"] is None and r["dropped"] == 0 and len(r["files"]) == 4
    counts = [count_frames(tmp_path / f) for f in r["files"]]
    assert np.allclose(counts, [29, 30, 30, 5], atol=1), counts
    assert not list(tmp_path.glob("*.part.mp4"))


# -------------------------------------------------------- senha da partida
def guest_login(guest, admin, password):
    code = admin.get("/api/auth/match").json()["code"]
    return guest.post("/api/auth/login", json={"password": password, "code": code.lower()})


def test_match_created_with_password_and_id(app):
    with TestClient(app) as admin:
        first = admin.post("/api/match", json={}).json()["id"]
        assert admin.post("/api/match", json={"password": "quadra-um"}).status_code == 422
        assert admin.get("/api/match").json()["id"] == first  # senha recusada não troca a partida
        admin.put("/api/auth/password", json={"new": "areia-quente"})
        assert admin.post("/api/match", json={"password": "quadra-um"}).status_code == 200
        guest = TestClient(app)
        assert "match_code" in guest.get("/api/auth/status").json()
        assert guest.get("/api/auth/status").json()["match_code"] is None  # só para quem entrou
        for body in ({"password": "quadra-um"}, {"password": "quadra-um", "code": "ZZZZZ"}):
            assert guest.post("/api/auth/login", json=body).status_code == 401
        code = admin.get("/api/auth/match").json()["code"]
        assert guest.post("/api/auth/login", json={"password": "areia-quente", "code": code}).status_code == 401
        assert guest_login(guest, admin, "quadra-um").status_code == 200
        assert guest.get("/api/auth/status").json()["match_code"] == code


def test_match_password_gives_access_only_to_that_match(app):
    with TestClient(app) as admin:
        assert admin.put("/api/auth/match", json={"password": "quadra-um"}).status_code == 409  # sem partida
        mid = admin.post("/api/match", json={}).json()["id"]
        assert admin.put("/api/auth/match", json={"password": "quadra-um"}).status_code == 422  # painel aberto
        admin.put("/api/auth/password", json={"new": "areia-quente"})
        assert admin.put("/api/auth/match", json={"password": "areia-quente"}).status_code == 422  # igual à do painel
        assert admin.put("/api/auth/match", json={"password": "quadra-um"}).json() ["enabled"]
        assert "quadra-um" not in app.state.core.auth.path.read_text()

        guest = TestClient(app)
        assert guest.get("/api/match").status_code == 401
        assert guest_login(guest, admin, "quadra-um").status_code == 200
        assert guest.get("/api/auth/status").json()["scope"] == "match"
        assert guest.get("/api/match").json()["id"] == mid
        assert guest.post("/api/match/point", json={"team": "A"}).json()["score"]["A"] == 1
        with guest.websocket_connect("/api/phone/ws") as ws:
            assert ws.receive_json() == {"ready": True}
        for method, path in [("GET", "/api/settings"), ("PUT", "/api/settings"), ("GET", "/api/matches"),
                             ("POST", "/api/match"), ("POST", "/api/match/end"), ("POST", "/api/match/reset"),
                             ("POST", "/api/match/close"), ("PUT", "/api/auth/password"), ("PUT", "/api/auth/match"),
                             ("POST", "/api/auth/password/remove"), ("POST", "/api/camera/connect"),
                             ("PUT", "/api/referee/config"), ("GET", "/api/validation/videos"),
                             ("DELETE", f"/api/matches/{mid}"), ("POST", "/api/court"),
                             ("GET", "/api/match/../settings"), ("GET", "/api/replays/x/../../settings")]:
            assert guest.request(method, path, json={}).status_code == 403, path

        # outra partida: quem entrou na anterior perde o acesso, e a senha antiga não vale
        with guest.websocket_connect("/api/ws") as ws:
            admin.post("/api/match", json={})
            with pytest.raises(WebSocketDisconnect) as e:
                for _ in range(200):
                    ws.receive_json()
            assert e.value.code == 4401
        assert guest.get("/api/match").status_code == 401
        assert guest_login(guest, admin, "quadra-um").status_code == 401
        assert admin.get("/api/auth/match").json() ["enabled"] is False
        assert admin.get("/api/settings").status_code == 200


def test_changing_match_password_ends_guest_sessions(app):
    with TestClient(app) as admin:
        admin.post("/api/match", json={})
        admin.put("/api/auth/password", json={"new": "areia-quente"})
        admin.put("/api/auth/match", json={"password": "quadra-um"})
        guest = TestClient(app)
        guest_login(guest, admin, "quadra-um")
        admin.put("/api/auth/match", json={"password": "quadra-dois"})
        assert guest.get("/api/match").status_code == 401
        guest_login(guest, admin, "quadra-dois")
        assert guest.get("/api/match").status_code == 200
        admin.put("/api/auth/match", json={"password": ""})
        assert guest.get("/api/match").status_code == 401

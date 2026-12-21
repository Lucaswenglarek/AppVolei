import time

import pytest
from fastapi.testclient import TestClient

from beach_referee.api.app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, autoconnect_camera=False)
    with TestClient(app) as c:
        yield c
    app.state.core.camera.disconnect()


def connect_synthetic(client):
    r = client.post("/api/camera/connect", json={"kind": "synthetic", "width": 640, "height": 360, "fps": 30})
    assert r.status_code == 200
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if client.get("/api/camera/status").json()["frames"] > 0:
            return
        time.sleep(0.05)
    raise AssertionError("câmera sintética não entregou frames")


def test_health_and_index(client):
    assert client.get("/api/health").json()["ok"]
    r = client.get("/")
    assert r.status_code == 200 and "Beach Referee" in r.text
    assert client.get("/static/js/app.js").status_code == 200


def test_match_flow(client):
    assert client.get("/api/match").json() is None
    s = client.post("/api/match", json={"team_a": "Alfa", "team_b": "Beta", "preset": "oficial"}).json()
    assert s["team_a"] == "Alfa" and s["status"] == "in_progress"
    client.post("/api/match/point", json={"team": "A"})
    s = client.post("/api/match/point", json={"side": "right"}).json()  # B começa à direita
    assert s["score"] == {"A": 1, "B": 1}
    pid = s["points"][0]["id"]
    s = client.post(f"/api/match/points/{pid}/correct", json={"team": "B"}).json()
    assert s["score"] == {"A": 0, "B": 2}
    s = client.post("/api/match/undo").json()
    assert s["score"] == {"A": 0, "B": 1}
    assert client.post("/api/match/pause").json()["status"] == "paused"
    assert client.post("/api/match/point", json={"team": "A"}).status_code == 409
    client.post("/api/match/resume")
    hist = client.get("/api/matches").json()
    assert len(hist) == 1 and hist[0]["team_a"] == "Alfa"
    csv = client.get(f"/api/matches/{s['id']}/report.csv")
    assert csv.status_code == 200 and "Alfa" in csv.text
    s = client.post("/api/match/reset").json()
    assert s["score"] == {"A": 0, "B": 0} and s["points"] == []


def test_discard_all_reviews(client):
    client.post("/api/match", json={"team_a": "Alfa", "team_b": "Beta", "preset": "oficial"})
    m = client.app.state.core.match
    m.submit_decision("A", 0.5, "teste 1", "e1")
    m.submit_decision(None, 0.3, "teste 2", "e2")
    assert len(client.get("/api/match").json()["pending_reviews"]) == 2
    s = client.post("/api/match/reviews/discard-all").json()
    assert s["pending_reviews"] == [] and s["score"] == {"A": 0, "B": 0}


def test_health_reports_local_only(tmp_path):
    app = create_app(tmp_path, autoconnect_camera=False)
    with TestClient(app) as c:
        assert c.get("/api/health").json()["local_only"] is None
        app.state.core.listen_host = "127.0.0.1"
        assert c.get("/api/health").json()["local_only"] is True
        app.state.core.listen_host = "0.0.0.0"
        assert c.get("/api/health").json()["local_only"] is False
    app.state.core.camera.disconnect()


def test_match_survives_restart(tmp_path):
    app = create_app(tmp_path, autoconnect_camera=False)
    with TestClient(app) as c:
        c.post("/api/match", json={"team_a": "X", "team_b": "Y"})
        c.post("/api/match/point", json={"team": "B"})
    app2 = create_app(tmp_path, autoconnect_camera=False)
    with TestClient(app2) as c:
        s = c.get("/api/match").json()
        assert s["team_a"] == "X" and s["score"]["B"] == 1


def test_court_calibration_flow(client):
    connect_synthetic(client)
    gt = client.get("/api/camera/synthetic-corners").json()
    body = {"name": "Quadra Teste", "image_size": gt["image_size"], "corners": gt["corners"]}
    prev = client.post("/api/court/preview", json=body)
    assert prev.status_code == 200 and len(prev.json()["overlay"]["outline"]) == 4
    assert client.post("/api/court", json=body).status_code == 200
    court = client.get("/api/court").json()
    assert court["active"]["name"] == "Quadra Teste" and len(court["saved"]) == 1
    # centro da quadra na imagem -> dentro
    cx = sum(p[0] for p in gt["corners"]) / 4
    cy = sum(p[1] for p in gt["corners"]) / 4
    r = client.post("/api/court/test-point", json={"x": cx, "y": cy, "image_size": gt["image_size"]}).json()
    assert r["call"] == "in"
    r = client.post("/api/court/test-point", json={"x": 5, "y": gt["image_size"][1] - 5}).json()
    assert r["call"] == "out"
    bad = dict(body, corners=[gt["corners"][0], gt["corners"][2], gt["corners"][1], gt["corners"][3]])
    assert client.post("/api/court/preview", json=bad).status_code == 422


def test_snapshot_and_stream(client):
    assert client.get("/api/camera/snapshot.jpg").status_code == 503
    connect_synthetic(client)
    snap = client.get("/api/camera/snapshot.jpg")
    assert snap.status_code == 200 and snap.content[:2] == b"\xff\xd8"
    with client.stream("GET", "/api/camera/stream.mjpg?max_frames=2") as r:
        data = b"".join(r.iter_bytes())
    assert data.count(b"--frame") == 2


def test_invalid_camera_config(client):
    r = client.post("/api/camera/connect", json={"kind": "rtsp", "source": "http://x"})
    assert r.status_code == 422


def test_settings(client):
    r = client.put("/api/settings", json={"review_threshold": 0.9})
    assert r.json()["review_threshold"] == 0.9
    assert client.put("/api/settings", json={"recording_mode": "xyz"}).status_code == 422


def test_websocket_pushes_state(client):
    client.post("/api/match", json={"team_a": "A1", "team_b": "B1"})
    with client.websocket_connect("/api/ws") as ws:
        kinds = {ws.receive_json()["type"] for _ in range(2)}
    assert kinds == {"match", "camera"}

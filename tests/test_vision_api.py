"""Testes das rotas da Fase 2 e da gravação de clipes."""

from __future__ import annotations

import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from beach_referee.api.app import create_app
from beach_referee.recording import ClipRecorder
from beach_referee.video.manager import Frame


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "data")
    with TestClient(app) as c:
        yield c


def wait_for(fn, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    return fn()


def test_clip_recorder_writes_playable_avi(tmp_path):
    rec = ClipRecorder(tmp_path)
    rec.start(fps=10, label="teste 1")
    for i in range(15):
        img = np.full((120, 160, 3), i * 10, np.uint8)
        rec.on_frame(Frame(img, i, time.monotonic()))
    wait_for(lambda: rec.status().get("frames", 0) >= 15)
    info = rec.stop()
    assert info["frames"] == 15 and info["size"] == [160, 120]
    clips = rec.list()
    assert len(clips) == 1 and clips[0]["name"].endswith("teste-1")
    import cv2

    cap = cv2.VideoCapture(str(rec.path_of(clips[0]["name"])))
    n = 0
    while cap.read()[0]:
        n += 1
    cap.release()
    assert n == 15
    assert rec.delete(clips[0]["name"]) and rec.list() == []


def test_clip_recorder_stops_at_max_seconds(tmp_path):
    rec = ClipRecorder(tmp_path)
    rec.start(fps=10, max_seconds=1)
    for i in range(30):
        rec.on_frame(Frame(np.zeros((60, 80, 3), np.uint8), i, time.monotonic()))
    assert wait_for(lambda: not rec.active)
    rec.stop()
    assert rec.list()[0]["frames"] == 10


def test_vision_status_and_toggle(client):
    s = client.get("/api/vision/status").json()
    assert s["enabled"] is True and s["detector"] == "classic"
    assert wait_for(lambda: client.get("/api/vision/status").json()["processed"] > 5)
    s = client.post("/api/vision/enable", json={"enabled": False}).json()
    assert s["enabled"] is False
    assert client.get("/api/settings").json()["analysis_enabled"] is False


def test_vision_tracks_ball_in_simulation(client):
    # simulação: a bola é sacada logo no início; o rastreador deve pegá-la
    assert wait_for(lambda: client.get("/api/vision/status").json()["track"], timeout=15)


def test_vision_config_falls_back_without_onnx_model(client):
    r = client.put("/api/vision/config", json={"detector": "onnx", "onnx_model_path": "nao-existe.onnx"}).json()
    assert r["detector"] == "classic" and "ONNX" in r["warning"]
    assert client.put("/api/vision/config", json={"detector": "xyz"}).status_code == 422
    r = client.put("/api/vision/config", json={"detector": "classic"}).json()
    assert r["warning"] is None


def test_trajectories_api(client):
    assert isinstance(client.get("/api/vision/trajectories").json(), list)
    assert client.get("/api/vision/trajectories/nao-existe").status_code == 404
    assert client.delete("/api/vision/trajectories").status_code == 200


def test_clip_api_flow(client):
    assert wait_for(lambda: client.get("/api/camera/status").json()["state"] == "connected")
    assert client.post("/api/clips/stop").status_code == 409
    r = client.post("/api/clips/start", json={"label": "api", "max_seconds": 5})
    assert r.status_code == 200
    assert client.post("/api/clips/start", json={}).status_code == 409  # já gravando
    wait_for(lambda: client.get("/api/clips").json()["recording"].get("frames", 0) >= 5)
    info = client.post("/api/clips/stop").json()
    assert info["frames"] >= 5
    clips = client.get("/api/clips").json()["clips"]
    assert len(clips) == 1
    name = clips[0]["name"]
    v = client.get(f"/api/clips/{name}/video")
    assert v.status_code == 200 and v.content[:4] == b"RIFF"
    st = client.post(f"/api/clips/{name}/analyze").json()
    assert st["config"]["kind"] == "file"
    assert client.get("/api/clips/../settings/video").status_code == 404
    assert client.delete(f"/api/clips/{name}").status_code == 409  # em uso pela câmera
    client.post("/api/camera/disconnect")
    assert client.delete(f"/api/clips/{name}").status_code == 200
    assert client.get("/api/clips").json()["clips"] == []


def test_stream_with_analysis_overlay(client):
    wait_for(lambda: client.get("/api/camera/status").json()["state"] == "connected")
    r = client.get("/api/camera/stream.mjpg?overlay=true&max_frames=2")
    assert r.status_code == 200 and r.content.count(b"\xff\xd8") >= 2

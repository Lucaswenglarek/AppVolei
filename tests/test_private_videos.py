"""Vídeos por partida, vistos só por quem criou, e partida só com placar."""

import logging
import sys
import time
from types import SimpleNamespace

import cv2
import numpy as np
from fastapi.testclient import TestClient
from test_users import admin, app, member  # noqa: F401 - `app` é fixture

from beach_referee.recording import MatchRecorder
from beach_referee.recording.match_recorder import match_of
from beach_referee.video import CameraConfig, CameraManager
from beach_referee.video.phone_source import PhoneHub, PhoneSource


def film(rec, n=10):
    img = np.random.default_rng(0).integers(0, 255, (240, 320, 3), np.uint8)
    for i in range(n):
        rec.on_frame(SimpleNamespace(media_ts=i / 30, timestamp=0.0, image=img))
        time.sleep(0.005)


def test_video_belongs_to_who_created_the_match(app):  # noqa: F811
    ana, bia, boss = member(app, "ana"), member(app, "bia"), admin(app)
    m = ana.post("/api/match", json={"password": "quadra-um"}).json()
    code = ana.get("/api/auth/match").json()["code"]
    guest = TestClient(app)
    guest.post("/api/auth/login", json={"code": code, "password": "quadra-um"})
    assert guest.post("/api/phone/recording/start").status_code == 200  # um convidado filma
    film(app.state.core.match_recorder)
    ana.post("/api/match/end")
    b = bia.post("/api/match", json={}).json()  # outra partida encerra a gravação
    assert not app.state.core.match_recorder.status()["active"]

    base = f"/api/matches/{m['id']}/videos"
    [v] = ana.get(base).json()
    assert ana.get("/api/matches").json()[0]["videos"] == 1
    r = ana.get(f"{base}/{v['name']}", headers={"Range": "bytes=0-9"})
    assert r.status_code == 206 and r.headers["content-type"] == "video/mp4" and len(r.content) == 10
    for other in (bia, boss, guest):
        assert other.get(base).status_code in (401, 403, 404)
        assert other.get(f"{base}/{v['name']}").status_code in (401, 403, 404)
        assert other.delete(f"/api/matches/{m['id']}").status_code in (401, 403, 404)
    assert bia.get(f"/api/matches/{b['id']}/videos/{v['name']}").status_code == 404
    assert boss.get("/api/validation/videos").json()["videos"] == []
    assert boss.get(f"/api/validation/videos/videos/{v['name']}/frame/0").status_code == 404
    assert boss.delete(f"/api/validation/videos/videos/{v['name']}").status_code == 404

    assert ana.delete(f"/api/matches/{m['id']}").status_code == 200
    assert not list(app.state.core.match_recorder.dir.glob("*.mp4"))


def test_replay_is_private_after_the_match(app):  # noqa: F811
    ana, bia, boss = member(app, "ana"), member(app, "bia"), admin(app)
    ana.post("/api/match", json={})
    replays = app.state.core.replays
    for i in range(20):
        replays.add_image(i, i / 30, np.zeros((90, 160, 3), np.uint8))
    rid = ana.post("/api/replays", json={}).json()["id"]
    assert boss.get(f"/api/replays/{rid}").status_code == 200  # ao vivo o administrador acompanha
    ana.post("/api/match/end")
    bia.post("/api/match", json={})
    assert replays.status()["buffered_s"] == 0  # as imagens da anterior não passam adiante
    assert ana.get(f"/api/replays/{rid}").json()["ready"]
    assert bia.get(f"/api/replays/{rid}").status_code == 404
    assert boss.get(f"/api/replays/{rid}/frame/0").status_code == 404
    assert boss.get("/api/replays").json()["replays"] == []


def test_deleting_account_deletes_its_matches_and_videos(app):  # noqa: F811
    ana, boss = member(app, "ana"), admin(app)
    m = ana.post("/api/match", json={}).json()
    ana.post("/api/phone/recording/start")
    film(app.state.core.match_recorder)
    uid = boss.get("/api/users").json()["users"][0]["id"]
    assert boss.delete(f"/api/users/{uid}").status_code == 200
    st = app.state.core
    assert st.match is None and st.matches.get(m["id"]) is None
    assert not list(st.match_recorder.dir.glob("*.mp4"))


def test_score_only_match(app):  # noqa: F811
    ana = member(app, "ana")
    m = ana.post("/api/match", json={"video": False}).json()
    assert m["video"] is False
    assert ana.post("/api/match/point", json={"team": "A"}).json()["score"]["A"] == 1
    st = app.state.core
    st.settings["referee_mode"] = "auto"
    st._on_decision(SimpleNamespace(id="d1", contact_id="c1", winner_side="left", confidence=1.0,
                                    reason="x", to_dict=dict))
    assert st.decisions[-1]["outcome"] == "not_applied" and st.match.state()["score"] == {"A": 1, "B": 0}
    assert ana.post("/api/match/video", json={"on": True}).json()["video"] is True
    ana.post("/api/phone/recording/start")
    film(st.match_recorder)
    ana.post("/api/match/video", json={"on": False})
    assert not st.match_recorder.status()["active"]
    assert ana.get("/api/matches").json()[0]["videos"] == 1


def test_match_of_ignores_other_files():
    ident = "20261221-221312-ab12"
    assert match_of(f"partida-{ident}-20261221221400-parte01.mp4") == ident
    assert match_of(f"partida-{ident}-20261221221400-parte01.part.mp4") is None
    assert match_of("partida-20261221-221312-parte01.mp4") is None
    assert match_of("treino.mp4") is None


def test_recording_plays_in_browsers(tmp_path):
    rec = MatchRecorder(tmp_path)
    rec.start("20261221-221312-ab12")
    film(rec, 60)
    r = rec.stop()
    assert r["error"] is None and len(r["files"]) == 1
    cap = cv2.VideoCapture(str(tmp_path / r["files"][0]), cv2.CAP_FFMPEG)
    code = int(cap.get(cv2.CAP_PROP_FOURCC)).to_bytes(4, "little").decode().lower()
    frames = 0
    while cap.read()[0]:
        frames += 1
    cap.release()
    assert abs(frames - 60) <= 1
    assert code in ("h264", "avc1"), code


def test_waiting_for_phone_is_not_an_error_and_logs_once(caplog):
    hub = PhoneHub()
    mgr = CameraManager(lambda cfg: PhoneSource(phone_hub=hub), reconnect_delay=0.02)
    with caplog.at_level(logging.INFO, logger="beach_referee.video.manager"):
        mgr.connect(CameraConfig.from_dict({"kind": "phone"}))
        time.sleep(0.4)
        st = mgr.status()
        token = hub.attach()
        ok, jpg = cv2.imencode(".jpg", np.zeros((90, 160, 3), np.uint8))
        for i in range(100):
            hub.push(token, i * 33.0, jpg.tobytes())
            time.sleep(0.02)
            if mgr.status()["state"] == "connected" and mgr.latest_frame():
                break
        assert mgr.status()["state"] == "connected"
        mgr.disconnect()
    assert st["state"] == "waiting" and st["reconnects"] == 0
    assert sum("Esperando o celular" in r.getMessage() for r in caplog.records) == 1


def test_recording_still_works_without_h264(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "av", None)  # como se a biblioteca faltasse
    rec = MatchRecorder(tmp_path)
    rec.start()
    film(rec)
    assert rec.stop()["error"] is None and len(list(tmp_path.glob("*.mp4"))) == 1

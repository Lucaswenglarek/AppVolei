"""Testes da Fase 3: câmera 3D, ajuste balístico, detecção e registro de contatos."""

from __future__ import annotations

import math

import numpy as np
import pytest
from fastapi.testclient import TestClient

from beach_referee.api.app import create_app
from beach_referee.court import CourtCalibration
from beach_referee.court.camera import (
    CameraModel,
    fit_ballistic,
    fit_ballistic_drag,
    integrate_drag,
)
from beach_referee.tools.evaluate import evaluate_synthetic
from beach_referee.vision.contact import ContactDetector
from beach_referee.vision.contact_log import ContactLog
from beach_referee.vision.interfaces import BallTrack, ContactEvent, TrackPoint

W, H = 1280, 720
R = 0.105
DRAG = 0.036


def court_from_camera(cam: CameraModel) -> CourtCalibration:
    corners = [cam.project_point(x, y, 0) for x, y in [(0, 0), (16, 0), (16, 8), (0, 8)]]
    return CourtCalibration("teste", (W, H), corners)


@pytest.fixture(scope="module")
def cam():
    return CameraModel.look_at((8, -10, 4.5), (8, 4, 1.6), 0.594 * W, (W, H))


# ---------------------------------------------------------------- câmera 3D
@pytest.mark.parametrize(
    "center,target,fpw",
    [((8, -10, 4.5), (8, 4, 1.6), 0.594), ((4, -6, 2.5), (9, 4, 0.5), 0.75), ((8, -15, 8), (8, 4, 0), 1.2)],
)
def test_camera_recovered_from_court_homography(center, target, fpw):
    truth = CameraModel.look_at(center, target, fpw * W, (W, H))
    cal = court_from_camera(truth)
    est = cal.camera()
    assert est is not None
    assert np.allclose(est.center, truth.center, atol=0.05)
    assert abs(est.focal - truth.focal) / truth.focal < 0.01
    s = est.summary()
    assert abs(s["height_m"] - center[2]) < 0.05


def test_camera_rejects_impossible_calibration():
    # lado distante maior que o próximo: só uma câmera abaixo do chão veria assim
    inverted = CourtCalibration("ruim", (W, H), [(400, 600), (880, 600), (1200, 200), (80, 200)])
    assert inverted.camera() is None
    # retângulo perfeito na imagem: exigiria uma lente de focal infinita
    flat = CourtCalibration("plana", (W, H), [(100, 600), (1100, 600), (1101, 200), (101, 200)])
    assert flat.camera() is None


def test_intersect_height_inverts_projection(cam):
    u, v = cam.project_point(3.2, 7.1, R)
    x, y = cam.intersect_height(u, v, R)
    assert math.dist((x, y), (3.2, 7.1)) < 1e-6


def _observe(cam, p0, v0, ts, drag, noise, rng):
    pos, _ = integrate_drag(np.array(p0, float), np.array(v0, float), ts - ts[0], drag)
    return cam.project(pos) + rng.normal(0, noise, (len(ts), 2))


def test_ballistic_fit_recovers_3d_trajectory(cam):
    rng = np.random.default_rng(1)
    ts = np.arange(12) / 30
    p0, v0 = (5.0, 3.0, 2.5), (4.0, 1.0, -2.0)
    uv = _observe(cam, p0, v0, ts, 0.0, 0.3, rng)
    p, v, rms = fit_ballistic(cam, ts, uv)
    # com uma câmera só, o erro maior é na profundidade (ao longo do raio)
    assert np.linalg.norm(p - p0) < 0.4 and np.linalg.norm(v - v0) < 0.8 and rms < 1.0


def test_drag_fit_beats_plain_fit_on_fast_ball(cam):
    rng = np.random.default_rng(2)
    ts = np.arange(12) / 30
    p0, v0 = (3.0, 2.0, 2.8), (14.0, 3.0, -1.0)  # ataque forte: arrasto relevante
    uv = _observe(cam, p0, v0, ts, DRAG, 0.3, rng)
    pd, vd, _ = fit_ballistic_drag(cam, ts, uv, DRAG)
    pp, vp, _ = fit_ballistic(cam, ts, uv)
    end_true, _ = integrate_drag(np.array(p0), np.array(v0), ts[-1:] - ts[0], DRAG)
    end_drag, _ = integrate_drag(pd, vd, ts[-1:] - ts[0], DRAG)
    end_plain = pp + vp * ts[-1] + 0.5 * np.array([0, 0, -9.81]) * ts[-1] ** 2
    assert np.linalg.norm(end_drag[0] - end_true[0]) < 0.2
    assert np.linalg.norm(end_drag[0] - end_true[0]) <= np.linalg.norm(end_plain - end_true[0]) + 0.02


# ------------------------------------------------------------ detecção
def _ballistic_frames(p0, v0, t0, fps, stop):
    """Quadros de um voo (gravidade + arrasto) até `stop(pos)`; devolve quadros e estado final exato."""
    fine = np.arange(0, 3, 1 / 2000)
    pos, vel = integrate_drag(np.array(p0, float), np.array(v0, float), fine, DRAG)
    end = next(i for i in range(len(fine)) if stop(pos[i], vel[i]))
    t_end = t0 + fine[end]
    k0 = math.ceil(t0 * fps - 1e-9)
    frames = []
    k = k0
    while k / fps < t_end:
        j = int(round((k / fps - t0) * 2000))
        frames.append((k / fps, pos[j]))
        k += 1
    return frames, t_end, pos[end], vel[end]


def _feed(det: ContactDetector, cam, frames, fps, noise=0.4, seed=0):
    rng = np.random.default_rng(seed)
    track = BallTrack(1)
    events: list[ContactEvent] = []
    for i, (t, p) in enumerate(frames):
        u, v = cam.project_point(*p)
        u += rng.normal(0, noise)
        v += rng.normal(0, noise)
        r = cam.radius_px(*p, R)
        track.points.append(TrackPoint(t, i, u, v, r, 0.0, 0.0, mx=u, my=v))
        events += det.update(track, t, [])
    t_end = frames[-1][0] + 1.0
    events += det.update(None, t_end, [track])
    return events


def _detector(cam):
    d = ContactDetector()
    d.configure(court_from_camera(cam), W, H)
    return d


@pytest.mark.parametrize("landing", [(5.0, 6.0), (15.9, 2.0), (12.0, -0.3), (3.0, 8.15)])
def test_ground_bounce_is_detected_with_position_and_time(cam, landing):
    fps = 30
    # bola vinda do outro lado da rede, descendo até a areia no ponto `landing`
    start = (9.5 if landing[0] < 8 else 6.5, 4.0, 2.8)
    dist = math.dist(start[:2], landing)
    T = 0.75
    v0 = ((landing[0] - start[0]) / T * 1.08, (landing[1] - start[1]) / T * 1.08, (R - start[2] + 4.9 * T * T) / T)
    fr1, t_land, p_land, v_land = _ballistic_frames(start, v0, 0.0, fps, lambda p, v: v[2] < 0 and p[2] <= R)
    v_out = (v_land[0] * 0.5, v_land[1] * 0.5, -v_land[2] * 0.2)
    fr2, _, _, _ = _ballistic_frames(p_land, v_out, t_land, fps, lambda p, v: v[2] < 0 and p[2] <= R)
    assert dist > 1
    events = _feed(_detector(cam), cam, fr1 + fr2, fps)
    assert len(events) == 1
    ev = events[0]
    cp = ev.evidence["court_point"]
    assert math.dist(cp, p_land[:2]) < 0.15
    assert abs(ev.timestamp - t_land) < 0.02
    truth_in = -R <= p_land[0] <= 16 + R and -R <= p_land[1] <= 8 + R
    assert ev.evidence["call"]["call"] == ("in" if truth_in else "out")
    assert ev.confidence > 0.7
    assert ev.id.startswith("c") and ev.evidence["observed"] is True


def test_low_dig_is_not_a_ground_contact(cam):
    fps = 30
    start, v0 = (11.0, 3.0, 3.0), (-6.0, 1.0, 0.5)
    fr1, t_hit, p_hit, v_hit = _ballistic_frames(start, v0, 0.0, fps, lambda p, v: v[2] < 0 and p[2] <= 0.35)
    # manchete rente ao chão: a bola sobe rápido de novo
    fr2, _, _, _ = _ballistic_frames(p_hit, (1.0, 0.5, 8.0), t_hit, fps, lambda p, v: v[2] < 0 and p[2] <= 2.0)
    assert _feed(_detector(cam), cam, fr1 + fr2, fps) == []


def test_ball_flying_without_contact_produces_nothing(cam):
    fps = 30
    fr, _, _, _ = _ballistic_frames((2.0, 3.0, 2.0), (6.0, 1.0, 6.0), 0.0, fps, lambda p, v: v[2] < 0 and p[2] <= 1.2)
    assert _feed(_detector(cam), cam, fr, fps) == []


def test_contact_ids_are_unique_after_reset(cam):
    d = _detector(cam)
    a = d._run
    d.reset()
    assert d._run != a


def test_frame_clock_removes_capture_jitter_and_survives_gaps():
    from beach_referee.vision.pipeline import FrameClock

    rng = np.random.default_rng(3)
    clock = FrameClock()
    errs = []
    for seq in range(1, 301):
        true_t = 100 + seq / 30
        if seq == 200:
            true_t += 2.0  # pausa da câmera
        if seq > 200:
            true_t += 2.0
        out = clock(seq, true_t + rng.uniform(0, 0.015))  # chegada atrasada de 0 a 15 ms
        if 30 < seq < 195 or seq > 230:
            errs.append(abs(out - true_t - 0.0075))
    assert max(errs) < 0.004


# ------------------------------------------------------------ registro
def _event(cid="c1", conf=0.95, call="in", near=False):
    return ContactEvent(
        id=cid, image_point=(100.0, 200.0), timestamp=1.0, frame_seq=30, confidence=conf,
        evidence={"court_point": [3.0, 4.0], "call": {"call": call, "near_line": near, "distance_to_boundary": 1.0},
                  "uncertainty_m": 0.05, "observed": True},
    )


def test_contact_log_review_flags_verdicts_and_persistence(tmp_path):
    log = ContactLog(tmp_path)
    a = log.add(_event("c1"), 0.85, snapshot=np.zeros((40, 60, 3), np.uint8))
    b = log.add(_event("c2", conf=0.5), 0.85)
    c = log.add(_event("c3", near=True), 0.85)
    assert not a["needs_review"] and a["snapshot"] and log.snapshot_path("c1").exists()
    assert b["needs_review"] and "confiança baixa" in b["review_reasons"]
    assert c["needs_review"] and "perto da linha" in c["review_reasons"]
    assert [i["id"] for i in log.list()] == ["c3", "c2", "c1"]
    log.set_verdict("c2", "out")
    with pytest.raises(ValueError):
        log.set_verdict("c1", "talvez")
    assert log.set_verdict("nao-existe", "in") is None
    s = log.stats()
    assert s["total"] == 3 and s["needs_review"] == 1 and s["reviewed"] == 1 and s["agreement"] == 0.0
    # recarrega do disco
    log2 = ContactLog(tmp_path)
    assert log2.get("c2")["verdict"] == "out" and len(log2.list()) == 3
    assert log2.clear() == 3 and log2.list() == [] and not list((tmp_path / "snapshots").glob("*.jpg"))
    assert ContactLog(tmp_path).list() == []


def test_contact_log_keeps_bounded_history(tmp_path):
    log = ContactLog(tmp_path, keep=5)
    for i in range(12):
        log.add(_event(f"c{i}"))
    assert len(log.list()) == 5
    assert len(ContactLog(tmp_path, keep=5).list()) == 5


def test_contacts_api(tmp_path):
    app = create_app(tmp_path / "data")
    with TestClient(app) as client:
        st = app.state.core
        st._on_contact(_event("cx1", conf=0.4), np.full((50, 50, 3), 128, np.uint8))
        r = client.get("/api/vision/contacts").json()
        assert r["stats"]["total"] == 1 and r["contacts"][0]["id"] == "cx1"
        assert r["contacts"][0]["needs_review"] is True
        assert client.get("/api/vision/contacts/cx1").json()["confidence"] == 0.4
        snap = client.get("/api/vision/contacts/cx1/snapshot")
        assert snap.status_code == 200 and snap.content[:2] == b"\xff\xd8"
        assert client.get("/api/vision/contacts/nada/snapshot").status_code == 404
        assert client.put("/api/vision/contacts/cx1/verdict", json={"verdict": "x"}).status_code == 422
        assert client.put("/api/vision/contacts/cx1/verdict", json={"verdict": "in"}).json()["verdict"] == "in"
        assert client.put("/api/vision/contacts/nada/verdict", json={"verdict": "in"}).status_code == 404
        assert client.get("/api/vision/status").json()["contacts"]["reviewed"] == 1
        assert client.delete("/api/vision/contacts").json() == {"deleted": 1}


def test_court_api_reports_estimated_camera(tmp_path, cam):
    cal = court_from_camera(cam)
    app = create_app(tmp_path / "data")
    with TestClient(app) as client:
        body = {"image_size": [W, H], "corners": [list(p) for p in cal.corners]}
        r = client.post("/api/court/preview", json=body).json()
        assert r["camera_model"] and abs(r["camera_model"]["height_m"] - 4.5) < 0.05


# ------------------------------------------------------------ avaliação
@pytest.mark.slow
def test_synthetic_benchmark_meets_phase3_criteria():
    """Critério da Fase 3 (simulação): todos os quiques achados, nenhum toque confundido."""
    r = evaluate_synthetic(seconds=38.2, width=1280, height=720, fps=30)
    assert r["contact_recall"] == 1.0
    assert r["false_contacts"] == 0
    assert r["call_accuracy"] == 1.0
    assert r["contact_error_m_p50"] < 0.10
    assert r["contact_error_m_max"] < 0.30
    assert r["contact_time_ms_p50"] < 20

"""Testes da Fase 2: detector, rastreador, trajetórias, ONNX (decodificação) e avaliação."""

from __future__ import annotations

import math
import random

import cv2
import numpy as np
import pytest

from beach_referee.tools.evaluate import evaluate_synthetic
from beach_referee.vision.detector_classic import ClassicBallDetector
from beach_referee.vision.interfaces import BallDetection
from beach_referee.vision.onnx_detector import decode_yolo_output, letterbox
from beach_referee.vision.tracker import BallTracker
from beach_referee.vision.trajectories import TrajectoryRecorder

FPS = 30.0


def det(x, y, r=8.0, t=0.0, seq=0, score=0.9):
    return BallDetection(x, y, r, score, t, seq)


def parabola(i, x0=200.0, y0=500.0, vx=600.0, vy=-700.0, g=900.0):
    t = i / FPS
    return x0 + vx * t, y0 + vy * t + 0.5 * g * t * t


# ---------------------------------------------------------------- detector
def _sand(w=640, h=360, seed=0):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), (140, 180, 210), np.uint8)
    noise = rng.integers(-6, 7, size=(h, w, 1), dtype=np.int16)
    return np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)


def test_classic_detector_finds_moving_ball_and_ignores_static_scene():
    d = ClassicBallDetector()
    d.configure(640, 360, (4.0, 12.0))
    found = []
    for i in range(60):
        img = _sand(seed=i)
        if i >= 30:  # bola entra depois que o fundo foi aprendido
            x, y = 100 + 8 * (i - 30), 200 - 3 * (i - 30)
            cv2.circle(img, (x, y), 7, (40, 210, 240), -1, cv2.LINE_AA)
            dets = d.detect(img, i / FPS, i)
            found.append(min((math.hypot(q.x - x, q.y - y) for q in dets), default=99))
        else:
            assert d.detect(img, i / FPS, i) == [] or i < 5
    assert sum(e < 2.0 for e in found) >= 27  # >= 90% dos quadros com a bola


def test_classic_detector_rejects_elongated_and_oversized_blobs():
    d = ClassicBallDetector()
    d.configure(640, 360, (4.0, 12.0))
    for i in range(30):
        d.detect(_sand(seed=i), i / FPS, i)
    img = _sand(seed=99)
    cv2.rectangle(img, (100, 100), (160, 110), (30, 30, 200), -1)  # linha/braço
    cv2.rectangle(img, (300, 100), (360, 220), (30, 30, 200), -1)  # corpo
    assert d.detect(img, 1.0, 30) == []


# ---------------------------------------------------------------- tracker
def test_tracker_follows_noisy_parabola_with_gaps():
    rnd = random.Random(1)
    tr = BallTracker(frame_width=1280)
    errs = []
    for i in range(40):
        x, y = parabola(i)
        dets = [] if i in (15, 16, 17) else [det(x + rnd.gauss(0, 1), y + rnd.gauss(0, 1), t=i / FPS, seq=i)]
        track = tr.update(dets, i / FPS, i)
        if i >= 5:
            assert track is not None, f"perdeu a bola no quadro {i}"
            errs.append(math.hypot(track.points[-1].x - x, track.points[-1].y - y))
    assert track.track_id == 1  # nunca trocou de trajetória
    assert max(errs) < 6.0
    gap_pts = [p for p in track.points if p.seq in (15, 16, 17)]
    assert gap_pts and not any(p.measured for p in gap_pts)  # previstos durante a oclusão


def test_tracker_ignores_static_and_jittering_objects():
    rnd = random.Random(2)
    tr = BallTracker(frame_width=1280)
    for i in range(90):
        dets = [
            det(400, 300, t=i / FPS, seq=i),  # objeto parado
            det(700 + rnd.uniform(-6, 6), 200 + rnd.uniform(-6, 6), t=i / FPS, seq=i),  # cabeça mexendo
        ]
        assert tr.update(dets, i / FPS, i) is None


def test_tracker_keeps_ball_when_distractor_is_nearby():
    tr = BallTracker(frame_width=1280)
    for i in range(30):
        x, y = parabola(i)
        dets = [det(x, y, t=i / FPS, seq=i), det(x + 60, y + 40, r=8, t=i / FPS, seq=i)]
        track = tr.update(dets, i / FPS, i)
    assert track is not None
    assert math.hypot(track.points[-1].x - x, track.points[-1].y - y) < 3.0


def test_tracker_accepts_hit_as_maneuver():
    tr = BallTracker(frame_width=1280)
    track = None
    for i in range(45):
        if i < 20:
            x, y = parabola(i)
        else:  # toque: a bola muda de direção bruscamente
            x0, y0 = parabola(20)
            x, y = parabola(i - 20, x0, y0, vx=-500.0, vy=-600.0)
        track = tr.update([det(x, y, t=i / FPS, seq=i)], i / FPS, i) or track
    assert track is not None and track.track_id == 1
    assert any(p.maneuver for p in track.points)
    assert math.hypot(track.points[-1].x - x, track.points[-1].y - y) < 3.0


def test_tracker_finishes_track_after_ball_disappears():
    tr = BallTracker(frame_width=1280)
    for i in range(20):
        x, y = parabola(i)
        tr.update([det(x, y, t=i / FPS, seq=i)], i / FPS, i)
    for i in range(20, 40):
        tr.update([], i / FPS, i)
    assert tr.track is None
    fin = tr.pop_finished()
    assert len(fin) == 1 and fin[0].status == "finished"
    assert all(p.seq < 20 for p in fin[0].points if p.measured)


def test_tracker_velocity_and_direction():
    tr = BallTracker(frame_width=1280)
    for i in range(15):
        x, y = 100 + 20 * i, 400.0  # 600 px/s para a direita
        track = tr.update([det(x, y, t=i / FPS, seq=i)], i / FPS, i)
    assert track.speed == pytest.approx(600, rel=0.05)
    assert abs(track.direction_deg) < 3


# ------------------------------------------------------------- trajetórias
def test_trajectory_recorder_saves_lists_and_exports(tmp_path):
    tr = BallTracker(frame_width=1280)
    for i in range(25):
        x, y = parabola(i)
        tr.update([det(x, y, t=i / FPS, seq=i)], i / FPS, i)
    tr.flush()
    rec = TrajectoryRecorder(tmp_path)
    for t in tr.pop_finished():
        rec.add(t, {"frame_size": [1280, 720]})
    items = rec.list()
    assert len(items) == 1 and rec.count == 1
    full = rec.get(items[0]["id"])
    assert full["n_measured"] >= 20 and full["frame_size"] == [1280, 720]
    csv = TrajectoryRecorder.to_csv(full)
    assert csv.splitlines()[0].startswith("t;") and len(csv.splitlines()) == full["n_points"] + 1
    # reabre do disco
    assert TrajectoryRecorder(tmp_path).list()[0]["id"] == items[0]["id"]
    assert rec.delete_all() == 1 and rec.list() == []


def test_short_tracks_are_not_recorded(tmp_path):
    tr = BallTracker(frame_width=1280)
    for i in range(5):
        x, y = parabola(i)
        tr.update([det(x, y, t=i / FPS, seq=i)], i / FPS, i)
    tr.flush()
    rec = TrajectoryRecorder(tmp_path)
    for t in tr.pop_finished():
        rec.add(t, {})
    assert rec.count == 0


# -------------------------------------------------------------------- ONNX
def test_letterbox_keeps_aspect_ratio():
    img = np.zeros((720, 1280, 3), np.uint8)
    out, scale, pad = letterbox(img, 640)
    assert out.shape == (640, 640, 3)
    assert scale == pytest.approx(0.5) and pad == (0, 140)


def test_decode_yolo_output_maps_back_to_original_image():
    nc = 80
    out = np.zeros((1, 4 + nc, 200), np.float32)  # modelos reais: N = 8400
    # caixa 0: bola em (320, 320) da entrada, 20x20 px, score 0.9
    out[0, :4, 0] = [320, 320, 20, 20]
    out[0, 4 + 32, 0] = 0.9
    # caixa 1: quase a mesma (deve sumir no NMS)
    out[0, :4, 1] = [321, 320, 20, 20]
    out[0, 4 + 32, 1] = 0.8
    # caixa 2: pessoa (classe 0), ignorada
    out[0, :4, 2] = [100, 100, 50, 120]
    out[0, 4 + 0, 2] = 0.95
    res = decode_yolo_output(out, 32, 0.25, scale=0.5, pad=(0, 140))
    assert len(res) == 1
    x, y, r, s = res[0]
    assert (x, y) == pytest.approx((640, 360)) and r == pytest.approx(20) and s == pytest.approx(0.9)
    # também aceita a saída transposta (N, 4+nc)
    assert len(decode_yolo_output(out[0].T, 32, 0.25, 0.5, (0, 140))) == 1


def test_onnx_detector_reports_missing_model(tmp_path):
    from beach_referee.vision.factory import create_detector

    d, warn = create_detector({"detector": "onnx", "onnx_model_path": str(tmp_path / "nao-existe.onnx")})
    assert d.name == "classic" and warn and "ONNX" in warn


# --------------------------------------------------------------- avaliação
@pytest.mark.slow
def test_synthetic_benchmark_meets_phase2_criteria():
    """Critério da Fase 2 (simulação): erro < 5 px em 95% dos quadros rastreados."""
    r = evaluate_synthetic(seconds=12, width=1280, height=720, fps=30)
    assert r["tracking_rate"] >= 0.9
    assert r["error_p95_px"] < 5.0
    assert r["occlusion_ok_rate"] in (None, 1.0) or r["occlusion_ok_rate"] >= 0.9
    assert r["false_track_frames"] <= 3

"""Fase 4: arbitragem automática (rali, saque, último toque, decisão, placar)."""

from __future__ import annotations

import numpy as np
import pytest

from beach_referee.court import CourtCalibration
from beach_referee.court.camera import integrate_drag
from beach_referee.referee import RefereeEngine
from beach_referee.scoring import Match
from beach_referee.vision.interfaces import BallTrack, ContactEvent, TrackPoint

W, H, FPS = 1280, 720, 30.0
CORNERS = [[71.8, 528.9], [1208.2, 528.9], [968.1, 391.0], [311.9, 391.0]]


def _cal() -> CourtCalibration:
    return CourtCalibration("t", (W, H), CORNERS)


def _engine(ctx=None) -> RefereeEngine:
    e = RefereeEngine(context_getter=(lambda: ctx or {}))
    e.configure(_cal(), W, H)
    return e


def _flight(cam, p0, v0, t0, dur, track_id=1, seq0=0, maneuver_first=False) -> list[TrackPoint]:
    times = t0 + np.arange(0, dur, 1 / FPS)
    pos, _ = integrate_drag(np.array(p0, float), np.array(v0, float), times - t0, 0.036)
    pts = []
    for i, (t, p) in enumerate(zip(times, pos, strict=True)):
        u, v = cam.project_point(*p)
        pts.append(TrackPoint(float(t), seq0 + i, u, v, 6.0, 0, 0, measured=True, mx=u, my=v,
                              maneuver=maneuver_first and i == 0))
    return pts


def _contact(cid: str, t: float, x: float, y: float, conf: float = 1.0) -> ContactEvent:
    in_court = 0 <= x <= 16 and 0 <= y <= 8
    return ContactEvent(
        id=cid, timestamp=t, frame_seq=int(t * FPS), image_point=(0.0, 0.0), confidence=conf,
        evidence={"kind": "kink", "court_point": [x, y], "call": {"call": "in" if in_court else "out",
                                                  "distance_to_boundary": 1.0, "near_line": False}},
    )


def _serve_track(cam, side="left", t0=1.0):
    if side == "left":
        return _flight(cam, (-1.0, 3.0, 2.8), (14.0, 0.5, 2.0), t0, 0.6)
    return _flight(cam, (17.0, 5.0, 2.8), (-14.0, -0.5, 2.0), t0, 0.6)


def _feed(e: RefereeEngine, pts: list[TrackPoint], track_id=1, contacts=None):
    tr = BallTrack(track_id, points=pts)
    return e.update(None, pts[-1].t + 0.05, [tr], contacts or [])


def _settle(e: RefereeEngine, contacts, tracks=None):
    """Entrega os contatos e espera a janela de confirmação (bola continuou em jogo?)."""
    t = max(c.timestamp for c in contacts)
    out = e.update(None, t + 0.02, tracks or [], contacts)
    out += e.update(None, t + e.cfg.confirm_s + 0.05, [], [])
    return out


def test_serve_starts_rally_and_in_ball_scores_for_other_side():
    e = _engine({"server_side": "left"})
    _feed(e, _serve_track(e.cam))
    assert e.state == "live" and e.rally["serve_side"] == "left" and not e.rally["serve_mismatch"]
    out = _settle(e, [_contact("c1", 2.9, 12.0, 4.0)])
    assert len(out) == 1
    d = out[0]
    assert d.call == "in" and d.winner_side == "left" and d.confidence == 1.0
    assert "direita" in d.reason
    assert e.state == "idle"


def test_out_ball_scores_against_last_touch():
    e = _engine()
    _feed(e, _serve_track(e.cam))
    # recepção do lado direito que vai para fora atrás da quadra esquerda
    hit = _flight(e.cam, (12.0, 4.0, 1.0), (-11.0, 0.0, 6.0), 2.2, 0.5, track_id=2, seq0=100)
    _feed(e, hit, track_id=2)
    out = _settle(e, [_contact("c2", 3.5, -1.5, 4.0)])
    d = out[0]
    assert d.call == "out" and d.winner_side == "left"
    assert d.evidence["last_touch"]["side"] == "right"


def test_out_from_serve_scores_for_receiving_team():
    e = _engine()
    _feed(e, _serve_track(e.cam, "right"))
    d = _settle(e, [_contact("c3", 2.4, -0.8, 4.0)])[0]
    assert d.winner_side == "left" and "saque" in d.reason


def test_contact_outside_rally_is_ignored():
    e = _engine()
    # bola devolvida ao sacador: lançamento baixo e lento, não é saque
    _feed(e, _flight(e.cam, (8.0, 4.0, 1.5), (-6.0, 0.0, 3.0), 1.0, 0.6))
    assert e.state == "idle"
    assert _settle(e, [_contact("c4", 2.4, 2.0, 4.0)]) == []
    assert e.ignored == 1


def test_serve_mismatch_lowers_confidence():
    e = _engine({"server_side": "right"})
    _feed(e, _serve_track(e.cam, "left"))
    assert e.rally["serve_mismatch"]
    d = _settle(e, [_contact("c5", 2.9, 12.0, 4.0)])[0]
    assert d.confidence == 0.5 and "saque-x-placar" in d.factors


def test_ball_under_net_is_uncertain():
    e = _engine()
    _feed(e, _serve_track(e.cam))
    d = _settle(e, [_contact("c6", 2.9, 8.1, 4.0)])[0]
    assert d.confidence < 0.85 and "lado-da-queda" in d.factors


def test_no_ball_timeout_ends_rally():
    e = _engine()
    pts = _serve_track(e.cam)
    _feed(e, pts)
    assert e.state == "live"
    e.update(None, pts[-1].t + 2.0, [], [])
    assert e.state == "idle" and e.log[-1]["kind"] == "rally_end"


def test_manual_rally_start():
    e = _engine()
    e.start_rally(5.0, "manual")
    d = _settle(e, [_contact("c7", 5.5, 3.0, 4.0)])[0]
    assert d.winner_side == "right"


def test_without_camera_3d_uses_dead_time_and_lower_confidence():
    e = RefereeEngine()
    e.configure(None, W, H)
    d = _settle(e, [_contact("c8", 1.0, 3.0, 4.0)])[0]
    assert d.winner_side == "right" and d.confidence == 0.7
    assert _settle(e, [_contact("c9", 3.0, 3.0, 4.0)]) == []  # logo após a anterior
    d2 = _settle(e, [_contact("c10", 8.0, -1.0, 4.0)])[0]
    assert d2.winner_side is None  # fora, sem último toque conhecido → revisão


def test_ground_bounce_is_not_a_touch():
    e = _engine()
    _feed(e, _flight(e.cam, (4.0, 4.0, 0.1), (1.0, 0.0, 3.0), 1.0, 0.5, maneuver_first=True))
    assert len(e.touches) == 0


# ------------------------------------------------------------------ placar
def test_submit_decision_force_review():
    m = Match()
    assert m.submit_decision("A", 1.0, "teste", "d1", force_review=True) == "review"
    assert m.state()["score"] == {"A": 0, "B": 0} and m.pending[0].suggested_team == "A"
    assert m.submit_decision("A", 1.0, "teste", "d2") == "awarded"
    assert m.submit_decision("A", 1.0, "teste", "d2") == "duplicate"


# --------------------------------------------------------------------- API
@pytest.fixture()
def client(tmp_path):
    from fastapi.testclient import TestClient

    from beach_referee.api.app import create_app

    app = create_app(tmp_path, autoconnect_camera=False)
    with TestClient(app) as c:
        yield c


def _decision(winner_side="right", conf=1.0, cid="cx"):
    from beach_referee.vision.interfaces import RefereeDecision

    return RefereeDecision(id=f"d-{cid}", contact_id=cid, timestamp=1.0, call="in", court_point=(3.0, 4.0),
                           winner_side=winner_side, confidence=conf, reason="Bola dentro na quadra da esquerda")


def test_api_referee_modes(client):
    st = client.app.state.core
    client.post("/api/match", json={"team_a": "A", "team_b": "B", "team_a_side": "left"})
    # modo padrão: assistido → toda decisão vira revisão sugerida
    assert client.get("/api/referee").json()["mode"] == "assist"
    st._on_decision(_decision("right", cid="c1"))
    m = client.get("/api/match").json()
    assert m["score"] == {"A": 0, "B": 0}
    assert m["pending_reviews"][0]["suggested_team"] == "B"
    # automático: confiança alta vai ao placar; baixa vira revisão
    assert client.put("/api/referee/config", json={"mode": "auto"}).json()["mode"] == "auto"
    st._on_decision(_decision("left", cid="c2"))
    st._on_decision(_decision("left", conf=0.5, cid="c3"))
    m = client.get("/api/match").json()
    assert m["score"]["A"] == 1 and len(m["pending_reviews"]) == 2
    # desligado: só registra
    client.put("/api/referee/config", json={"mode": "off"})
    st._on_decision(_decision("left", cid="c4"))
    r = client.get("/api/referee").json()
    assert client.get("/api/match").json()["score"]["A"] == 1
    assert r["history"][0]["outcome"] == "not_applied" and r["decisions"] == 4
    assert client.put("/api/referee/config", json={"mode": "x"}).status_code == 422


def test_api_decision_follows_side_switch(client):
    st = client.app.state.core
    client.put("/api/referee/config", json={"mode": "auto"})
    client.post("/api/match", json={"team_a": "A", "team_b": "B", "team_a_side": "left"})
    client.post("/api/match/swap-sides")
    st._on_decision(_decision("left", cid="c1"))  # A agora está à direita
    assert client.get("/api/match").json()["score"] == {"A": 0, "B": 1}


def test_api_rally_requires_analysis(client):
    assert client.post("/api/referee/rally").status_code == 409
    assert client.post("/api/referee/rally/end").status_code == 200
    assert "referee" in client.get("/api/vision/status").json()


def test_api_paused_match_does_not_score(client):
    st = client.app.state.core
    client.put("/api/referee/config", json={"mode": "auto"})
    client.post("/api/match", json={})
    client.post("/api/match/pause")
    st._on_decision(_decision("left", cid="c1"))
    assert client.get("/api/match").json()["score"] == {"A": 0, "B": 0}
    assert client.get("/api/referee").json()["last"]["outcome"] == "not_applied"


@pytest.mark.slow
def test_referee_benchmark_synthetic():
    from beach_referee.tools.evaluate import evaluate_synthetic

    r = evaluate_synthetic(seconds=63, width=1280, height=720, fps=30)
    assert r["rallies"] >= 5
    assert r["referee_auto_wrong"] == 0
    assert r["referee_false_auto"] == 0
    assert r["referee_missed"] == 0
    assert r["referee_correct"] == r["rallies"]
    assert r["referee_latency_ms_max"] < 500
    assert r["false_track_frames"] <= 5


def test_contact_vetoed_when_ball_keeps_rising():
    """Defesa rente à areia confundida com quique: a bola sobe logo depois → não é ponto."""
    e = _engine()
    _feed(e, _serve_track(e.cam))
    c = _contact("cv", 2.9, 12.0, 4.0)
    u, v = e.cam.project_point(12.0, 4.0, 0.105)
    c.image_point = (u, v)
    up = _flight(e.cam, (12.0, 4.0, 0.35), (-2.0, 0.0, 8.0), 2.92, 0.4, track_id=3, seq0=300)
    out = _settle(e, [c], tracks=[BallTrack(3, points=up)])
    assert out == [] and e.vetoed == 1
    assert "continuou em jogo" in e.log[-1]["text"]
    assert e.state == "live"  # o rali segue


def test_unseen_touch_sends_out_call_to_review():
    """Bola cai muito longe de onde o último toque visto mandava: houve desvio (bloqueio)."""
    e = _engine()
    _feed(e, _serve_track(e.cam))
    attack = _flight(e.cam, (6.6, 3.5, 3.0), (12.0, 0.5, -2.0), 2.2, 0.3, track_id=2, seq0=100)
    _feed(e, attack, track_id=2)
    d = _settle(e, [_contact("cb", 3.6, 17.0, 4.3)])[0]
    assert "toque-nao-visto" in d.factors and d.confidence < 0.85
    assert d.evidence["last_touch"]["landing_miss_m"] > 1.5
    assert "não viu" in d.reason


def test_consistent_out_call_has_no_unseen_touch_factor():
    e = _engine()
    _feed(e, _serve_track(e.cam))
    hit = _flight(e.cam, (12.0, 4.0, 1.0), (-14.0, 0.0, 6.0), 2.2, 0.5, track_id=2, seq0=100)
    _feed(e, hit, track_id=2)
    land = e._predicted_landing(e.touches[-1])
    assert land[0] < 0  # cai fora, atrás da quadra esquerda
    d = _settle(e, [_contact("cc", 3.5, land[0], land[1])])[0]
    assert "toque-nao-visto" not in d.factors and d.evidence["last_touch"]["landing_miss_m"] < 0.2

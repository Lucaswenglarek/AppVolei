"""Avaliação do pipeline contra o gabarito da simulação.

    python -m beach_referee.tools.evaluate --width 1920 --height 1080 --fps 60
    python -m beach_referee.tools.evaluate --contacts   # tabela lance a lance (contatos e decisões)

Rastreamento (quadros com a bola em VOO; parada na areia não conta):
  detection_rate     bola visível com uma candidata no lugar certo
  tracking_rate      bola visível e a trajetória FINAL (já revisada pelo
                     rastreador após cada toque) está nela
  live_lag_frames    quadros em que a posição AO VIVO ainda seguia a curva
                     antiga logo após um toque (o rastreador espera 3 pontos)
  error_p50/p95      erro (px) da trajetória final
  occlusion_ok       bola escondida e posição prevista perto dela
  false_track        trajetória sobre outro objeto ou sem bola em jogo

Contato com a areia (primeiro toque de cada pouso):
  contact_recall          pousos detectados (até 0,25 s de diferença)
  false_contacts          contatos sem pouso real (ex.: toque de jogador)
  contact_time_ms         erro do instante
  contact_error_m         erro do ponto na quadra (p50, p95, máx.)
  call_accuracy           dentro/fora igual ao gabarito
  review_flagged          lances marcados para revisão (perto da linha)

Arbitragem (fim de cada rali; as devoluções de bola entre ralis NÃO são ponto):
  referee_correct         ralis com a equipe vencedora certa (qualquer confiança)
  referee_auto            decisões com confiança >= 85% (iriam direto ao placar)
  referee_auto_wrong      decisões automáticas ERRADAS (o número que mais importa)
  referee_review          decisões que iriam para revisão humana
  referee_missed          ralis sem decisão
  referee_false           decisões sem fim de rali real (ex.: bola devolvida)
  referee_false_auto      dessas, quantas iriam direto ao placar (deve ser 0)
  (ralis cujo saque cai no aquecimento do detector não entram na conta)
  referee_latency_ms      do contato real até a decisão (tempo do vídeo)
"""

from __future__ import annotations

import argparse
import json
import math
import time

import numpy as np

from beach_referee.court import CourtCalibration
from beach_referee.court.model import classify_court_point
from beach_referee.referee import RefereeEngine
from beach_referee.video.synthetic import SyntheticSource
from beach_referee.vision.detector_classic import ClassicBallDetector
from beach_referee.vision.pipeline import AnalysisPipeline


def _pct(values: list[float], q: float) -> float | None:
    return round(float(np.percentile(values, q)), 3) if values else None


def evaluate_synthetic(
    seconds: float | None = 20.0,
    width: int = 1280,
    height: int = 720,
    fps: float = 30.0,
    calibrated: bool = True,
    players: bool = True,
    warmup_frames: int = 10,
    camera_3d: bool = True,
    with_rows: bool = False,
    stress=None,
) -> dict:
    src = SyntheticSource(width, height, fps, players=players, stress=stress)
    src.open()
    if seconds is None:
        seconds = src.period + 0.2  # um ciclo inteiro do roteiro
    cal = CourtCalibration("sim", (width, height), src.ground_truth_corners) if calibrated else None
    if cal is not None and not camera_3d:
        cal._camera = None  # força o modo sem câmera 3D (só homografia)
    # o "placar" da avaliação sabe de que lado é o saque de cada rali (como um placar em dia)
    tl = src.timeline
    serves = []
    prev_ground = -1.0
    for e in tl.events:
        if e["type"] == "hit" and e["t"] > prev_ground:
            serves.append((e["t"], "left" if e["x"] < 8 else "right"))
            prev_ground = math.inf
        elif e["type"] == "ground" and e.get("rally") is not None:
            prev_ground = e["t"]

    def server_side(t_now: float) -> str | None:
        tau = t_now % src.period
        past = [sd for ts_, sd in serves if ts_ <= tau + 0.5]
        return past[-1] if past else serves[-1][1]

    clock = {"t": 0.0}
    referee = RefereeEngine(context_getter=lambda: {"server_side": server_side(clock["t"])})
    pipe = AnalysisPipeline(ClassicBallDetector(), calibration_getter=lambda: cal, referee=referee)

    n = int(seconds * fps)
    frames: list[tuple[int, dict, bool]] = []  # (seq, verdade, ao vivo certo?)
    final: dict[int, tuple[float, float, bool]] = {}  # seq -> posição na trajetória final
    dets_ok: dict[int, bool] = {}
    contacts = []
    decisions: list[tuple[float, object]] = []
    t_proc = 0.0
    for i in range(n):
        img = src.read()
        truth = dict(src.last_truth)
        t = i / fps
        clock["t"] = t
        t0 = time.perf_counter()
        res = pipe.process(img, t, i)
        t_proc += time.perf_counter() - t0
        contacts += res["contacts"]
        decisions += [(t, d) for d in res["decisions"]]
        track = res["track"]
        if track is not None:
            for p in track.points[-12:]:  # pontos recentes podem ter sido revistos
                final[p.seq] = (p.x, p.y, p.measured)
        last = track.points[-1] if track and track.points and track.points[-1].seq == i else None
        ball = truth["ball"]
        live_ok = False
        if ball is not None and last is not None:
            live_ok = math.hypot(last.x - ball[0], last.y - ball[1]) <= max(4.0, ball[2] * 1.2)
        if ball is not None and truth["visible"]:
            tol = max(4.0, ball[2] * 1.2)
            dets_ok[i] = any(math.hypot(d.x - ball[0], d.y - ball[1]) <= tol for d in res["detections"])
        frames.append((i, truth, live_ok))
    pipe.tracker.flush()
    t_end = n / fps + 2.0
    tail = pipe.contacts.update(None, t_end, pipe.tracker.pop_finished())
    tail += pipe.contacts.flush(t_end)
    contacts += tail
    decisions += [(t_end, d) for d in referee.update(None, t_end, [], tail)]

    vis = det_ok = trk_ok = occ = occ_ok = false_track = lag = 0
    errors: list[float] = []
    for i, truth, live_ok in frames:
        if i < warmup_frames:
            continue
        ball = truth["ball"]
        fp = final.get(i)
        in_play = ball is not None and truth["phase"] == "flight"
        if not in_play:
            if fp is not None and fp[2] and ball is None:
                false_track += 1
            continue
        tol = max(4.0, ball[2] * 1.2)
        if truth["visible"]:
            vis += 1
            det_ok += dets_ok.get(i, False)
            if fp is not None:
                e = math.hypot(fp[0] - ball[0], fp[1] - ball[1])
                if e <= tol:
                    trk_ok += 1
                    errors.append(e)
                    lag += not live_ok
                else:
                    false_track += 1
        else:
            occ += 1
            if fp is not None and math.hypot(fp[0] - ball[0], fp[1] - ball[1]) <= 3 * ball[2] + 4:
                occ_ok += 1

    # ------------------------------------------------------------- contatos
    t_start = warmup_frames / fps
    truths = [e for e in src.events_between(t_start, seconds, "ground") if e["first"]]
    L, Wd = 16.0, 8.0
    used: set[int] = set()
    rows = []
    t_err, p_err = [], []
    call_ok = 0
    flagged = 0
    for g in truths:
        best = None
        for j, c in enumerate(contacts):
            if j in used:
                continue
            dt = abs(c.timestamp - g["t"])
            if dt <= 0.25 and (best is None or dt < best[1]):
                best = (j, dt)
        truth_call = classify_court_point(g["x"], g["y"], L, Wd).call.value
        row = {"t": round(g["t"], 2), "truth": [round(g["x"], 2), round(g["y"], 2)], "truth_call": truth_call}
        if best is not None:
            j, dt = best
            used.add(j)
            c = contacts[j]
            ev = c.evidence
            cx, cy = ev["court_point"]
            err = math.hypot(cx - g["x"], cy - g["y"])
            t_err.append(dt * 1000)
            p_err.append(err)
            ok = ev["call"]["call"] == truth_call
            call_ok += ok
            flagged += bool(ev["call"]["near_line"])
            row.update(
                detected=[round(cx, 2), round(cy, 2)], error_m=round(err, 3), dt_ms=round(dt * 1000, 1),
                call=ev["call"]["call"], call_ok=ok, review=ev["call"]["near_line"],
                uncertainty_m=ev["uncertainty_m"], confidence=c.confidence, kind=ev["kind"],
                height_m=ev["height_m"], rebound=ev["rebound"],
            )
        rows.append(row)
    false_rows = []
    hits = src.events_between(0, seconds, "hit")
    for j, c in enumerate(contacts):
        if j in used:
            continue
        near_hit = min(hits, key=lambda h: abs(h["t"] - c.timestamp)) if hits else None
        false_rows.append({
            "t": round(c.timestamp, 2), "court_point": c.evidence["court_point"], "confidence": c.confidence,
            "nearest_hit": None if near_hit is None else
            {"t": round(near_hit["t"], 2), "z": near_hit["z"], "player": near_hit["player"]},
            "height_m": c.evidence["height_m"], "rebound": c.evidence["rebound"],
        })
    matched = len(used)

    # ----------------------------------------------------------- arbitragem
    # ralis cujo saque aconteceu enquanto o detector ainda aprendia o fundo não contam
    def serve_time(t_land: float) -> float:
        k, tau = divmod(t_land, src.period)
        before = [ts_ for ts_, _ in serves if ts_ < tau]
        return k * src.period + (before[-1] if before else 0.0)

    all_rallies = [e for e in src.events_between(t_start, seconds, "ground") if e.get("rally") is not None]
    rallies = [e for e in all_rallies if serve_time(e["t"]) >= t_start + 1.0]
    warmup_ends = [e["t"] for e in all_rallies if e not in rallies]
    used_d: set[int] = set()
    ref_rows = []
    correct = auto = auto_wrong = review = 0
    lat = []
    for g in rallies:
        best = None
        for j, (_, d) in enumerate(decisions):
            dt = abs(d.timestamp - g["t"])
            if j not in used_d and dt <= 0.3 and (best is None or dt < best[1]):
                best = (j, dt)
        row = {"t": round(g["t"], 2), "rally": g["rally"], "truth_winner": g["winner_side"], "truth_call": g["call"],
               "hard": bool(g.get("hard"))}
        if best is not None:
            j, _ = best
            used_d.add(j)
            t_emit, d = decisions[j]
            ok = d.winner_side == g["winner_side"]
            is_auto = d.winner_side is not None and d.confidence >= 0.85
            correct += ok
            auto += is_auto
            auto_wrong += is_auto and not ok
            review += not is_auto
            lat.append((t_emit - g["t"]) * 1000)
            row.update(winner=d.winner_side, ok=ok, confidence=d.confidence, reason=d.reason,
                       factors=d.factors, auto=is_auto, latency_ms=round((t_emit - g["t"]) * 1000))
        ref_rows.append(row)
    false_dec = [
        {"t": round(d.timestamp, 2), "winner": d.winner_side, "confidence": d.confidence, "reason": d.reason,
         "auto": d.winner_side is not None and d.confidence >= 0.85}
        for j, (_, d) in enumerate(decisions)
        if j not in used_d and not any(abs(d.timestamp - te) <= 0.3 for te in warmup_ends)
    ]
    result = {
        "stress": sorted(src.stress),
        "frames": n,
        "resolution": [width, height],
        "fps": fps,
        "calibrated": calibrated,
        "camera_3d": bool(cal is not None and cal.camera() is not None),
        "flight_frames_visible": vis,
        "occluded_frames": occ,
        "detection_rate": round(det_ok / vis, 4) if vis else None,
        "tracking_rate": round(trk_ok / vis, 4) if vis else None,
        "live_lag_frames": lag,
        "error_p50_px": _pct(errors, 50),
        "error_p95_px": _pct(errors, 95),
        "occlusion_ok_rate": round(occ_ok / occ, 3) if occ else None,
        "false_track_frames": false_track,
        "trajectories": pipe.recorder.count,
        "flights": len(hits),
        "landings": len(truths),
        "contact_recall": round(matched / len(truths), 3) if truths else None,
        "false_contacts": len(contacts) - matched,
        "contact_time_ms_p50": _pct(t_err, 50),
        "contact_time_ms_max": round(max(t_err), 1) if t_err else None,
        "contact_error_m_p50": _pct(p_err, 50),
        "contact_error_m_p95": _pct(p_err, 95),
        "contact_error_m_max": round(max(p_err), 3) if p_err else None,
        "call_accuracy": round(call_ok / matched, 3) if matched else None,
        "review_flagged": flagged,
        "rallies": len(rallies),
        "referee_correct": correct,
        "referee_auto": auto,
        "referee_auto_wrong": auto_wrong,
        "referee_review": review,
        "referee_missed": len(rallies) - len(used_d),
        "referee_false": len(false_dec),
        "referee_false_auto": sum(1 for r in false_dec if r["auto"]),
        "referee_latency_ms_p50": _pct(lat, 50),
        "referee_latency_ms_max": round(max(lat)) if lat else None,
        "ignored_contacts": referee.ignored,
        "ms_per_frame": round(1000 * t_proc / n, 2),
    }
    if with_rows:
        result["contacts"] = rows
        result["false_contact_list"] = false_rows
        result["decisions"] = ref_rows
        result["false_decisions"] = false_dec
        result["referee_log"] = list(referee.log)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description="Avalia detecção, rastreamento e contato na simulação")
    ap.add_argument("--seconds", type=float, default=None, help="padrão: um ciclo inteiro da simulação")
    ap.add_argument("--stress", default="", help="perturbações, ex.: lighting,shake ou all (veja tools.stress)")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=float, default=30)
    ap.add_argument("--no-calibration", action="store_true")
    ap.add_argument("--no-camera-3d", action="store_true", help="só homografia (sem ajuste 3D)")
    ap.add_argument("--no-players", action="store_true")
    ap.add_argument("--contacts", action="store_true", help="mostra a tabela lance a lance")
    a = ap.parse_args()
    r = evaluate_synthetic(
        a.seconds, a.width, a.height, a.fps, not a.no_calibration, not a.no_players,
        camera_3d=not a.no_camera_3d, with_rows=a.contacts, stress=a.stress or None,
    )
    print(json.dumps(r, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

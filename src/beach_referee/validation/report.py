"""Relatório de precisão: o sistema inteiro rodando num vídeo × a anotação humana.

    run = analyze_video_for_report("partida.mp4", cal)       # detecção → contato → arbitragem
    rep = compare(Annotations.load("partida.json"), run, cal)
    print(report_markdown(rep))

O que é medido (o que importa para arbitrar):
- quiques: achados / anotados, contatos falsos, erro do ponto (px e m), dentro/fora certo;
- ralis: decididos certo, ERRADOS no automático (o número mais grave), revisões,
  sem decisão, decisões falsas (sem fim de rali real);
- saques reconhecidos, atraso da decisão e cobertura do rastreamento durante os ralis.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any

import cv2
import numpy as np

from beach_referee.court import CourtCalibration
from beach_referee.court.model import classify_court_point
from beach_referee.referee import RefereeEngine
from beach_referee.validation.annotations import Annotations
from beach_referee.video.opencv_source import open_video_file
from beach_referee.vision.detector_classic import ClassicBallDetector
from beach_referee.vision.pipeline import AnalysisPipeline

BALL_R = 0.105
GROUND_TOL_S = 0.25  # quique anotado × contato do sistema
RALLY_TOL_S = 0.6  # fim de rali anotado × decisão
SERVE_TOL_S = 0.35


# ------------------------------------------------------------------ análise
def analyze_video_for_report(
    video: str,
    cal: CourtCalibration | None,
    detector=None,
    max_frames: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    review_threshold: float = 0.85,
) -> dict[str, Any]:
    """Roda detecção, rastreamento, contato e arbitragem em todos os quadros do vídeo."""
    cap = open_video_file(video)
    if not cap.isOpened():
        raise FileNotFoundError(f"Não foi possível abrir o vídeo: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if not (0 < fps < 1000):
        fps = 30.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    events: list[dict[str, Any]] = []
    referee = RefereeEngine()
    referee.event_sink = events.append
    pipe = AnalysisPipeline(detector or ClassicBallDetector(), calibration_getter=lambda: cal, referee=referee)
    contacts, decisions = [], []
    tracked: set[int] = set()
    n = 0
    t0 = time.perf_counter()
    size = None
    try:
        while True:
            if max_frames and n >= max_frames:
                break
            if should_stop and should_stop():
                break
            ok, img = cap.read()
            if not ok:
                break
            size = (img.shape[1], img.shape[0])
            res = pipe.process(img, n / fps, n)
            contacts += res["contacts"]
            decisions += res["decisions"]
            tr = res["track"]
            if tr is not None and tr.points and tr.points[-1].seq == n and tr.points[-1].measured:
                tracked.add(n)
            n += 1
            if progress and n % 15 == 0:
                progress(n, total)
    finally:
        cap.release()
    # fim do vídeo: fecha a trajetória e espera a confirmação dos últimos contatos
    pipe.tracker.flush()
    t_end = n / fps + 2.0
    tail = pipe.contacts.update(None, t_end, pipe.tracker.pop_finished())
    tail += pipe.contacts.flush(t_end)
    contacts += tail
    decisions += referee.update(None, t_end, [], tail)
    elapsed = time.perf_counter() - t0
    return {
        "video": str(video),
        "fps": fps,
        "frames": n,
        "image_size": list(size) if size else None,
        "calibrated": cal is not None,
        "camera_3d": bool(cal is not None and cal.camera() is not None),
        "review_threshold": review_threshold,
        "contacts": [c.to_dict() for c in contacts],
        "decisions": [d.to_dict() for d in decisions],
        "referee_events": events,
        "tracked_frames": sorted(tracked),
        "rejections": list(pipe.contacts.rejections),
        "processing_fps": round(n / elapsed, 1) if elapsed > 0 else None,
    }


# ------------------------------------------------------------- comparação
def _court_point(cal: CourtCalibration | None, u: float, v: float) -> tuple[float, float] | None:
    if cal is None:
        return None
    cam = cal.camera()
    if cam is not None:
        return cam.intersect_height(u, v, BALL_R)
    return cal.image_to_court((u, v))


def _pct(values: list[float], q: float) -> float | None:
    return round(float(np.percentile(values, q)), 3) if values else None


def compare(ann: Annotations, run: dict[str, Any], cal: CourtCalibration | None, skip_s: float = 1.0) -> dict[str, Any]:
    """Compara a análise com a anotação. `skip_s`: começo do vídeo ignorado (o detector aprende o fundo)."""
    fps = ann.fps
    thr = float(run.get("review_threshold", 0.85))
    if cal is not None and run.get("image_size"):
        cal = cal.scaled_to(*run["image_size"])
    L = cal.length if cal else 16.0
    Wd = cal.width if cal else 8.0

    def ts(e: dict[str, Any]) -> float:
        return e["frame"] / fps

    # ---------------------------------------------------------------- quiques
    grounds = [e for e in ann.of("ground") if ts(e) >= skip_s]
    contacts = [c for c in run["contacts"] if c["timestamp"] >= skip_s]
    used: set[int] = set()
    bounce_rows = []
    px_err, m_err = [], []
    call_ok = call_n = 0
    for g in grounds:
        tg = ts(g)
        best = None
        for j, c in enumerate(contacts):
            dt = abs(c["timestamp"] - tg)
            if j not in used and dt <= GROUND_TOL_S and (best is None or dt < best[1]):
                best = (j, dt)
        truth_pt = _court_point(cal, g["u"], g["v"])
        truth_call = g.get("call") or (
            classify_court_point(truth_pt[0], truth_pt[1], L, Wd).call.value if truth_pt else None)
        row: dict[str, Any] = {"frame": g["frame"], "t": round(tg, 2), "rally": g.get("rally", True),
                               "truth_call": truth_call, "found": best is not None}
        if best is not None:
            j, dt = best
            used.add(j)
            c = contacts[j]
            ev = c  # to_dict() traz as evidências no mesmo nível
            u, v = c["image_point"]
            e_px = math.hypot(u - g["u"], v - g["v"])
            px_err.append(e_px)
            row.update(dt_ms=round(dt * 1000), error_px=round(e_px, 1), confidence=c["confidence"],
                       call=(ev.get("call") or {}).get("call"), kind=ev.get("kind"))
            cp = ev.get("court_point")
            if cp and truth_pt:
                e_m = math.hypot(cp[0] - truth_pt[0], cp[1] - truth_pt[1])
                m_err.append(e_m)
                row["error_m"] = round(e_m, 3)
            if truth_call and row.get("call"):
                call_n += 1
                call_ok += row["call"] == truth_call
                row["call_ok"] = row["call"] == truth_call
        bounce_rows.append(row)
    false_contacts = [
        {"t": round(c["timestamp"], 2), "confidence": c["confidence"], "court_point": c.get("court_point")}
        for j, c in enumerate(contacts) if j not in used
    ]

    # ------------------------------------------------------------------ ralis
    # rali cujo saque caiu no começo ignorado também fica de fora (o sistema não podia vê-lo)
    all_serves = ann.of("serve")

    def serve_before(e: dict[str, Any]) -> float | None:
        prev = [ts(s) for s in all_serves if s["frame"] <= e["frame"]]
        return prev[-1] if prev else None

    ends = [e for e in ann.of("rally_end")
            if ts(e) >= skip_s and (serve_before(e) is None or serve_before(e) >= skip_s)]
    skipped_ends = [e["frame"] for e in ann.of("rally_end") if e not in ends and ts(e) >= skip_s]
    decisions = [d for d in run["decisions"] if d["timestamp"] >= skip_s
                 and not any(abs(d["timestamp"] - f / fps) <= RALLY_TOL_S for f in skipped_ends)]
    used_d: set[int] = set()
    rally_rows = []
    stats = {"correct": 0, "wrong": 0, "auto": 0, "auto_wrong": 0, "review": 0, "missed": 0}
    faults = 0
    latencies = []
    for e in ends:
        te = ts(e)
        best = None
        for j, d in enumerate(decisions):
            dt = abs(d["timestamp"] - te)
            if j not in used_d and dt <= RALLY_TOL_S and (best is None or dt < best[1]):
                best = (j, dt)
        row = {"frame": e["frame"], "t": round(te, 2), "truth_winner": e["winner_side"], "reason": e["reason"]}
        if best is None:
            if e["reason"] in ("fault", "other"):
                faults += 1
                row["result"] = "falta (fora do alcance do sistema)"
            else:
                stats["missed"] += 1
                row["result"] = "sem decisão"
            rally_rows.append(row)
            continue
        j, _ = best
        used_d.add(j)
        d = decisions[j]
        is_auto = d["winner_side"] is not None and d["confidence"] >= thr
        ok = d["winner_side"] == e["winner_side"]
        stats["correct"] += ok
        stats["wrong"] += (not ok) and d["winner_side"] is not None
        stats["auto"] += is_auto
        stats["auto_wrong"] += is_auto and not ok
        stats["review"] += not is_auto
        lat = d.get("decided_after_s")
        if lat is not None:
            latencies.append(lat)
        row.update(winner=d["winner_side"], confidence=d["confidence"], reason_system=d["reason"],
                   factors=d.get("factors"), auto=is_auto, ok=ok,
                   result=("CERTO" if ok else "ERRADO") + (" (automático)" if is_auto else " (revisão)"))
        rally_rows.append(row)
    false_decisions = [
        {"t": round(d["timestamp"], 2), "winner": d["winner_side"], "confidence": d["confidence"],
         "reason": d["reason"], "auto": d["winner_side"] is not None and d["confidence"] >= thr}
        for j, d in enumerate(decisions) if j not in used_d
    ]

    # ------------------------------------------------------------------ saques
    serves = [e for e in ann.of("serve") if ts(e) >= skip_s]
    sys_serves = [e for e in run["referee_events"] if e["kind"] == "serve" and e["t"] >= skip_s]
    used_s: set[int] = set()
    serve_ok = 0
    for s in serves:
        for j, e in enumerate(sys_serves):
            if j not in used_s and abs(e["t"] - ts(s)) <= SERVE_TOL_S:
                used_s.add(j)
                serve_ok += 1
                break

    # ----------------------------------------------- rastreamento durante ralis
    tracked = set(run.get("tracked_frames") or [])
    in_play = 0
    covered = 0
    for s in serves:
        nxt = [e["frame"] for e in ends if e["frame"] > s["frame"]]
        if not nxt:
            continue
        for f in range(s["frame"], nxt[0] + 1):
            in_play += 1
            covered += f in tracked

    n_rallies = len(ends) - faults
    return {
        "video": run["video"],
        "frames": run["frames"],
        "fps": fps,
        "annotation_source": ann.source,
        "calibrated": run.get("calibrated"),
        "camera_3d": run.get("camera_3d"),
        "processing_fps": run.get("processing_fps"),
        "review_threshold": thr,
        "skip_s": skip_s,
        "bounces": {
            "annotated": len(grounds),
            "found": len(used),
            "recall": round(len(used) / len(grounds), 3) if grounds else None,
            "false": len(false_contacts),
            "error_px_p50": _pct(px_err, 50),
            "error_px_max": round(max(px_err), 1) if px_err else None,
            "error_m_p50": _pct(m_err, 50),
            "error_m_max": round(max(m_err), 3) if m_err else None,
            "call_accuracy": round(call_ok / call_n, 3) if call_n else None,
        },
        "rallies": {
            "annotated": len(ends),
            "skipped_warmup": len(skipped_ends),
            "faults": faults,
            "decidable": n_rallies,
            **stats,
            "false": len(false_decisions),
            "false_auto": sum(1 for d in false_decisions if d["auto"]),
            "latency_s_p50": _pct(latencies, 50),
            "latency_s_max": round(max(latencies), 2) if latencies else None,
        },
        "serves": {"annotated": len(serves), "recognized": serve_ok},
        "tracking_in_rallies": round(covered / in_play, 3) if in_play else None,
        "bounce_rows": bounce_rows,
        "false_contacts": false_contacts,
        "rally_rows": rally_rows,
        "false_decisions": false_decisions,
    }


# ---------------------------------------------------------------- Markdown
def _p(v: float | None) -> str:
    return "—" if v is None else f"{100 * v:.0f}%"


def report_markdown(rep: dict[str, Any]) -> str:
    b, r, s = rep["bounces"], rep["rallies"], rep["serves"]
    lines = [
        f"# Relatório de precisão: {rep['video']}",
        "",
        f"{rep['frames']} quadros a {rep['fps']:g} fps · gabarito: {rep['annotation_source']} · "
        f"câmera 3D: {'sim' if rep['camera_3d'] else 'não'} · processado a {rep['processing_fps']} quadros/s · "
        f"primeiros {rep['skip_s']:g} s ignorados (aprendizado do fundo)",
        "",
        "## Resumo",
        "",
        "| Medida | Resultado |",
        "|---|---|",
        f"| **Pontos automáticos ERRADOS** | **{r['auto_wrong']}** (+ {r['false_auto']} sem fim de rali real) |",
        f"| Ralis decididos certo | {r['correct']}/{r['decidable']} "
        f"({r['auto']} automáticos, {r['review']} para revisão, {r['missed']} sem decisão) |",
        f"| Faltas sem quique (rede, 4 toques...) | {r['faults']} (o operador marca) |",
        f"| Decisões sem fim de rali real | {r['false']} |",
        f"| Quiques achados | {b['found']}/{b['annotated']} ({_p(b['recall'])}), {b['false']} contatos falsos |",
        f"| Erro do ponto do quique | mediana {b['error_m_p50'] if b['error_m_p50'] is not None else '—'} m, "
        f"máx. {b['error_m_max'] if b['error_m_max'] is not None else '—'} m "
        f"(imagem: {b['error_px_p50'] if b['error_px_p50'] is not None else '—'} px) |",
        f"| Dentro/fora certo | {_p(b['call_accuracy'])} |",
        f"| Saques reconhecidos | {s['recognized']}/{s['annotated']} |",
        f"| Bola rastreada durante os ralis | {_p(rep['tracking_in_rallies'])} |",
        f"| Atraso da decisão | mediana {r['latency_s_p50'] if r['latency_s_p50'] is not None else '—'} s |",
        "",
        "## Ralis",
        "",
        "| Quadro | Tempo | Gabarito | Sistema | Confiança | Resultado |",
        "|---|---|---|---|---|---|",
    ]
    side = {"left": "esquerda", "right": "direita", None: "—"}
    for row in rep["rally_rows"]:
        conf = f"{round(100 * row['confidence'])}%" if row.get("confidence") is not None else "—"
        sysw = side.get(row.get("winner")) if "winner" in row else "—"
        lines.append(f"| {row['frame']} | {row['t']:.1f} s | ponto {side[row['truth_winner']]} ({row['reason']}) "
                     f"| {sysw} | {conf} | {row['result']} |")
    if rep["false_decisions"]:
        lines += ["", "Decisões sem fim de rali real:", ""]
        lines += [f"- {d['t']:.1f} s: {d['reason']} (conf. {round(100 * d['confidence'])}%"
                  f"{', AUTOMÁTICA' if d['auto'] else ''})" for d in rep["false_decisions"]]
    missed = [x for x in rep["bounce_rows"] if not x["found"]]
    if missed or rep["false_contacts"]:
        lines += ["", "## Quiques com problema", ""]
        lines += [f"- {x['t']:.1f} s (quadro {x['frame']}): não detectado" for x in missed]
        lines += [f"- {c['t']:.1f} s: contato falso (conf. {round(100 * c['confidence'])}%)" for c in rep["false_contacts"]]
    lines += ["", "_Números de um vídeo só: para conclusões, junte vários vídeos e condições (sol, vento, horário)._"]
    return "\n".join(lines) + "\n"

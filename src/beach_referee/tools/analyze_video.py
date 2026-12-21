"""Análise offline de um vídeo gravado (partida real, clipe do sistema, celular...).

    python -m beach_referee.tools.analyze_video partida.mp4 --out resultados/ \
        --court data/courts/quadra-principal.json --annotated anotado.avi

Processa todos os quadros na velocidade máxima da máquina (sem descartar),
salva as trajetórias (JSON) e, opcionalmente, um vídeo com a análise desenhada.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2

from beach_referee.court import CourtCalibration
from beach_referee.storage import read_json
from beach_referee.video.opencv_source import open_video_file
from beach_referee.vision.factory import create_detector
from beach_referee.vision.pipeline import AnalysisPipeline
from beach_referee.vision.trajectories import TrajectoryRecorder


def analyze_video(
    video: str,
    out_dir: str | None = None,
    court_json: str | None = None,
    annotated: str | None = None,
    detector_settings: dict | None = None,
    max_frames: int | None = None,
) -> dict:
    cap = open_video_file(video)
    if not cap.isOpened():
        raise SystemExit(f"Não foi possível abrir {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if not (0 < fps < 1000):
        fps = 30.0
    cal = CourtCalibration.from_dict(read_json(Path(court_json))) if court_json else None
    detector, warn = create_detector(detector_settings or {})
    if warn:
        print(warn)
    recorder = TrajectoryRecorder(Path(out_dir) if out_dir else None)
    pipe = AnalysisPipeline(
        detector,
        recorder=recorder,
        calibration_getter=lambda: cal,
        meta_getter=lambda: {"source": str(video), "fps": fps},
    )
    writer = None
    n = 0
    with_track = 0
    t0 = time.perf_counter()
    while True:
        ok, img = cap.read()
        if not ok or (max_frames and n >= max_frames):
            break
        res = pipe.process(img, n / fps, n)
        if res["track"] is not None:
            with_track += 1
        if annotated:
            if writer is None:
                h, w = img.shape[:2]
                writer = cv2.VideoWriter(annotated, cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
            writer.write(pipe.draw(img.copy()))
        n += 1
    # encerra a trajetória em andamento no fim do vídeo
    pipe.tracker.flush()
    for fin in pipe.tracker.pop_finished():
        recorder.add(fin, {"source": str(video), "fps": fps})
    cap.release()
    if writer is not None:
        writer.release()
    elapsed = time.perf_counter() - t0
    return {
        "video": str(video),
        "frames": n,
        "fps_video": round(fps, 2),
        "frames_with_track": with_track,
        "track_coverage": round(with_track / n, 3) if n else 0.0,
        "trajectories": recorder.count,
        "processing_fps": round(n / elapsed, 1) if elapsed > 0 else None,
        "detector": detector.name,
        "calibrated": cal is not None,
        "out_dir": out_dir,
        "annotated": annotated,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Analisa um vídeo gravado (detecção + rastreamento da bola)")
    ap.add_argument("video")
    ap.add_argument("--out", help="Pasta para salvar as trajetórias (JSON)")
    ap.add_argument("--court", help="Arquivo JSON da calibração da quadra (data/courts/*.json)")
    ap.add_argument("--annotated", help="Gera um vídeo .avi com a análise desenhada")
    ap.add_argument("--detector", default="classic", choices=["classic", "onnx"])
    ap.add_argument("--model", help="Modelo .onnx (com --detector onnx)")
    ap.add_argument("--max-frames", type=int)
    a = ap.parse_args()
    settings = {"detector": a.detector, "onnx_model_path": a.model or ""}
    r = analyze_video(a.video, a.out, a.court, a.annotated, settings, a.max_frames)
    print(json.dumps(r, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

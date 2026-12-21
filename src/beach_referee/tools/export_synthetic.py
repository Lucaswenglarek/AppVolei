"""Grava um vídeo da simulação + calibração + anotação exata (gabarito).

    python -m beach_referee.tools.export_synthetic saida/ --stress lighting,compression

Serve para testar a cadeia inteira da Fase 5 sem vídeo real: o arquivo de vídeo
passa pela compressão do codificador (como uma câmera de verdade) e a anotação
segue exatamente o formato que a tela de anotação grava para vídeos reais.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2

from beach_referee.court import CourtCalibration
from beach_referee.court.model import classify_court_point
from beach_referee.storage import write_json
from beach_referee.validation.annotations import Annotations
from beach_referee.video.synthetic import BALL_RADIUS_M, SyntheticSource


def synthetic_annotations(src: SyntheticSource, seconds: float, video_name: str) -> Annotations:
    """Gabarito da simulação no formato de anotação (como um humano anotaria)."""
    fps = src.fps
    frames = int(seconds * fps)
    events = []
    in_rally = False
    for e in src.events_between(0.0, seconds):
        f = int(round(e["t"] * fps))
        if f >= frames:
            continue
        side = "left" if e["x"] < 8.0 else "right"
        if e["type"] == "hit":
            events.append({"type": "touch" if in_rally else "serve", "frame": f, "side": side})
            in_rally = True
        elif e["type"] == "ground" and e.get("first"):
            u, v = src.camera.project_point(e["x"], e["y"], BALL_RADIUS_M)
            rally = e.get("rally") is not None
            call = classify_court_point(e["x"], e["y"], 16.0, 8.0).call.value
            events.append({"type": "ground", "frame": f, "u": u, "v": v, "call": call, "rally": rally})
            if rally:
                events.append({"type": "rally_end", "frame": f, "winner_side": e["winner_side"], "reason": call})
                in_rally = False
    return Annotations(video=video_name, fps=fps, frames=frames, image_size=(src.width, src.height),
                       events=events, source="simulacao", annotator="gabarito da simulação")


def export_synthetic(
    out_dir: str | Path,
    seconds: float | None = None,
    width: int = 1280,
    height: int = 720,
    fps: float = 30,
    stress=None,
    codec: str = "mp4v",
) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    src = SyntheticSource(width, height, fps, stress=stress)
    src.open()
    seconds = seconds or src.period + 0.5
    ext = ".mp4" if codec == "mp4v" else ".avi"
    name = "simulacao" + ("-" + "-".join(sorted(src.stress)) if src.stress else "")
    video = out / f"{name}{ext}"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*codec), fps, (width, height))
    if not writer.isOpened():
        raise RuntimeError(f"Codec {codec} indisponível neste OpenCV (tente --codec MJPG)")
    for _ in range(int(seconds * fps)):
        writer.write(src.read())
    writer.release()
    court = out / f"{name}.court.json"
    write_json(court, CourtCalibration("simulacao", (width, height), src.ground_truth_corners).to_dict())
    ann = out / f"{name}.json"
    synthetic_annotations(src, seconds, video.name).save(ann)
    return {"video": str(video), "court": str(court), "annotations": str(ann)}


def main() -> None:
    ap = argparse.ArgumentParser(description="Grava vídeo + calibração + anotação exata da simulação")
    ap.add_argument("out_dir")
    ap.add_argument("--seconds", type=float)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--fps", type=float, default=30)
    ap.add_argument("--stress", default="", help="perturbações (veja tools.stress)")
    ap.add_argument("--codec", default="mp4v", help="mp4v (padrão) ou MJPG")
    a = ap.parse_args()
    r = export_synthetic(a.out_dir, a.seconds, a.width, a.height, a.fps, a.stress or None, a.codec)
    print(json.dumps(r, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

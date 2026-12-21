"""Avaliação da qualidade da imagem para avisar o operador."""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

MIN_BRIGHTNESS = 40
MAX_BRIGHTNESS = 215
MAX_OVEREXPOSED = 0.25
MIN_SHARPNESS = 25.0
MIN_RECOMMENDED_WIDTH = 1280
MIN_RECOMMENDED_FPS = 25


@dataclass
class FrameQuality:
    brightness: float
    sharpness: float
    overexposed_ratio: float
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "brightness": round(self.brightness, 1),
            "sharpness": round(self.sharpness, 1),
            "overexposed_ratio": round(self.overexposed_ratio, 3),
            "issues": list(self.issues),
        }


def assess_frame(frame: np.ndarray) -> FrameQuality:
    h, w = frame.shape[:2]
    if w > 640:
        frame = cv2.resize(frame, (640, int(h * 640 / w)), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    brightness = float(gray.mean())
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    over = float((gray >= 250).mean())
    issues: list[str] = []
    if brightness < MIN_BRIGHTNESS:
        issues.append("Imagem muito escura")
    elif brightness > MAX_BRIGHTNESS:
        issues.append("Imagem muito clara (exposição alta)")
    if over > MAX_OVEREXPOSED:
        issues.append("Muitas áreas estouradas (sol direto ou reflexo)")
    if sharpness < MIN_SHARPNESS:
        issues.append("Imagem desfocada, tremida ou sem detalhes")
    return FrameQuality(brightness, sharpness, over, issues)


def stream_issues(width: int, height: int, fps: float | None) -> list[str]:
    issues = []
    if width and width < MIN_RECOMMENDED_WIDTH:
        issues.append(f"Resolução baixa ({width}x{height}); recomendado 1920x1080")
    if fps is not None and 0 < fps < MIN_RECOMMENDED_FPS:
        issues.append(f"Taxa de quadros baixa ({fps:.0f} fps); recomendado 60 fps (mínimo 30)")
    return issues

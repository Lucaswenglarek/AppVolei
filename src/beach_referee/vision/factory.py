"""Escolha do detector pelas configurações ("classic" ou "onnx")."""

from __future__ import annotations

import logging
from typing import Any

from beach_referee.vision.detector_classic import ClassicBallDetector
from beach_referee.vision.interfaces import BallDetector

log = logging.getLogger(__name__)


def create_detector(settings: dict[str, Any]) -> tuple[BallDetector, str | None]:
    """Retorna (detector, aviso). Se o ONNX falhar, cai no clássico e avisa."""
    kind = settings.get("detector", "classic")
    if kind == "onnx":
        try:
            from beach_referee.vision.onnx_detector import OnnxBallDetector

            det = OnnxBallDetector(
                settings.get("onnx_model_path", ""),
                class_id=int(settings.get("onnx_class_id", 32)),
                conf_threshold=float(settings.get("onnx_confidence", 0.25)),
            )
            return det, None
        except Exception as e:  # noqa: BLE001
            log.warning("Detector ONNX indisponível (%s); usando o clássico", e)
            return ClassicBallDetector(), f"Detector ONNX indisponível: {e}. Usando o detector clássico."
    return ClassicBallDetector(), None

"""Visão computacional (Fases 2-4).

Somente os contratos estão definidos na Fase 1, para que detecção, rastreamento,
detecção de contato e arbitragem possam ser implementados e trocados de forma
independente (ex.: detector OpenCV clássico -> YOLO/ONNX -> Core ML/TFLite).
"""

from beach_referee.vision.interfaces import (
    BallDetection,
    BallDetector,
    BallTrack,
    ContactDetector,
    ContactEvent,
    RefereeDecision,
    Tracker,
)

__all__ = [
    "BallDetection",
    "BallDetector",
    "BallTrack",
    "ContactDetector",
    "ContactEvent",
    "RefereeDecision",
    "Tracker",
]

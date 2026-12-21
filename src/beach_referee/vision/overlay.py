"""Desenho da análise sobre o vídeo (candidatas, trajetória, previsão)."""

from __future__ import annotations

import cv2
import numpy as np

from beach_referee.vision.interfaces import BallDetection, ContactEvent, TrackPoint

C_CANDIDATE = (160, 160, 160)
C_TRAIL = (0, 215, 255)
C_PREDICTED = (255, 0, 255)
C_BALL = (60, 220, 60)
C_NEXT = (255, 255, 0)
C_MANEUVER = (40, 40, 255)


def draw_analysis(
    img: np.ndarray,
    detections: list[BallDetection],
    trail: list[TrackPoint],
    predicted: tuple[float, float] | None,
    status: str | None,
    show_candidates: bool = True,
) -> np.ndarray:
    th = max(1, img.shape[1] // 800)
    if show_candidates:
        for d in detections:
            cv2.circle(img, (int(d.x), int(d.y)), int(d.radius + 3 * th), C_CANDIDATE, 1, cv2.LINE_AA)
    for a, b in zip(trail, trail[1:], strict=False):
        color = C_TRAIL if b.measured else C_PREDICTED
        cv2.line(img, (int(a.x), int(a.y)), (int(b.x), int(b.y)), color, 2 * th, cv2.LINE_AA)
    for p in trail:
        if p.maneuver:
            cv2.circle(img, (int(p.x), int(p.y)), 4 * th, C_MANEUVER, -1, cv2.LINE_AA)
    if trail:
        last = trail[-1]
        color = C_BALL if last.measured else C_PREDICTED
        cv2.circle(img, (int(last.x), int(last.y)), int(last.r + 5 * th), color, 2 * th, cv2.LINE_AA)
        if predicted:
            cv2.circle(img, (int(predicted[0]), int(predicted[1])), 3 * th, C_NEXT, -1, cv2.LINE_AA)
    if status:
        cv2.putText(img, status, (12, img.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * th, (255, 255, 255), 2 * th, cv2.LINE_AA)
    return img


C_IN = (80, 200, 80)
C_OUT = (60, 60, 230)
C_REVIEW = (0, 190, 255)


def draw_contacts(img: np.ndarray, contacts: list[ContactEvent], review_threshold: float = 0.85) -> np.ndarray:
    """Marca os contatos recentes: DENTRO / FORA / REVISAR, com a confiança."""
    th = max(1, img.shape[1] // 800)
    for c in contacts:
        call = (c.evidence.get("call") or {})
        review = c.confidence < review_threshold or call.get("near_line") or not call
        if review:
            color, text = C_REVIEW, "REVISAR"
        elif call.get("call") == "in":
            color, text = C_IN, "DENTRO"
        else:
            color, text = C_OUT, "FORA"
        u, v = int(c.image_point[0]), int(c.image_point[1])
        cv2.ellipse(img, (u, v), (14 * th, 5 * th), 0, 0, 360, color, 2 * th, cv2.LINE_AA)
        label = f"{text} {c.confidence * 100:.0f}%"
        (tw, tht), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55 * th, 2 * th)
        x, y = u - tw // 2, v - 14 * th
        cv2.rectangle(img, (x - 4, y - tht - 4), (x + tw + 4, y + 4), (20, 20, 20), -1)
        cv2.putText(img, label, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.55 * th, color, 2 * th, cv2.LINE_AA)
    return img

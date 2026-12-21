"""Contratos do pipeline de análise.

    Frame -> BallDetector -> [BallDetection] -> Tracker -> BallTrack
          -> ContactDetector -> ContactEvent -> (calibração da quadra)
          -> RefereeEngine (rali, saque, último toque) -> RefereeDecision
          -> Match.submit_decision(...)

Cada etapa pode rodar no computador dedicado (Opção A) ou, parcialmente, num
dispositivo de borda (Opção B), trocando apenas a implementação.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

import numpy as np


@dataclass
class BallDetection:
    x: float  # centro em pixels (imagem original)
    y: float
    radius: float
    score: float  # confiança do detector (0..1)
    timestamp: float
    frame_seq: int


@dataclass
class TrackPoint:
    """Um ponto da trajetória. `measured=False` = posição prevista (bola escondida)."""

    t: float
    seq: int
    x: float
    y: float
    r: float
    vx: float  # px/s
    vy: float
    measured: bool = True
    maneuver: bool = False  # mudança brusca de trajetória (toque, ressalto)
    score: float = 0.0
    # posição detectada (sem o filtro de Kalman, que suaviza justamente as quebras
    # de trajetória que a detecção de contato procura); None = ponto previsto
    mx: float | None = None
    my: float | None = None

    @property
    def raw(self) -> tuple[float, float]:
        return (self.mx, self.my) if self.mx is not None and self.my is not None else (self.x, self.y)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for k in ("x", "y", "r", "vx", "vy", "score", "mx", "my"):
            if d[k] is not None:
                d[k] = round(d[k], 2)
        d["t"] = round(d["t"], 4)
        return d


@dataclass
class BallTrack:
    track_id: int
    points: list[TrackPoint] = field(default_factory=list)
    status: str = "tracking"  # tracking | coasting (bola escondida, posição prevista)
    lost_frames: int = 0
    predicted: tuple[float, float] | None = None  # próxima posição estimada
    velocity: tuple[float, float] | None = None  # px/s
    # Detecções de uma manobra não confirmada (ex.: bola quicando devagar na areia
    # antes de sumir). Não fazem parte da trajetória, mas servem de evidência de contato.
    orphans: list[TrackPoint] = field(default_factory=list)

    @property
    def speed(self) -> float:
        return math.hypot(*self.velocity) if self.velocity else 0.0

    @property
    def direction_deg(self) -> float | None:
        """Direção do movimento na imagem: 0° = direita, 90° = para cima."""
        if not self.velocity or self.speed < 1e-6:
            return None
        return math.degrees(math.atan2(-self.velocity[1], self.velocity[0]))

    def summary(self) -> dict[str, Any]:
        last = self.points[-1] if self.points else None
        return {
            "track_id": self.track_id,
            "status": self.status,
            "points": len(self.points),
            "lost_frames": self.lost_frames,
            "position": [round(last.x, 1), round(last.y, 1)] if last else None,
            "velocity": [round(v, 1) for v in self.velocity] if self.velocity else None,
            "speed_px_s": round(self.speed, 1),
            "direction_deg": None if self.direction_deg is None else round(self.direction_deg, 1),
            "predicted": [round(v, 1) for v in self.predicted] if self.predicted else None,
        }


@dataclass
class ContactEvent:
    id: str
    image_point: tuple[float, float]  # ponto de contato estimado (pixels)
    timestamp: float
    frame_seq: int
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "image_point": [round(self.image_point[0], 1), round(self.image_point[1], 1)],
            "timestamp": round(self.timestamp, 4),
            "frame_seq": self.frame_seq,
            "confidence": round(self.confidence, 3),
            **self.evidence,
        }


@dataclass
class RefereeDecision:
    """Fim de rali decidido pela arbitragem. A equipe sai do lado (o placar sabe quem está onde)."""

    id: str
    contact_id: str
    timestamp: float
    call: str  # "in" | "out"
    court_point: tuple[float, float]
    winner_side: str | None  # "left" | "right" (na imagem) | None = indefinido -> revisão
    confidence: float
    reason: str
    factors: dict[str, float] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "contact_id": self.contact_id,
            "timestamp": round(self.timestamp, 4),
            "call": self.call,
            "court_point": [round(self.court_point[0], 3), round(self.court_point[1], 3)],
            "winner_side": self.winner_side,
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "factors": self.factors,
            **self.evidence,
        }


class BallDetector(Protocol):
    name: str

    def configure(self, width: int, height: int, radius_range: tuple[float, float] | None) -> None: ...

    def detect(self, image: np.ndarray, timestamp: float, frame_seq: int) -> list[BallDetection]: ...

    def reset(self) -> None: ...


class Tracker(Protocol):
    def update(self, detections: list[BallDetection], timestamp: float, frame_seq: int) -> BallTrack | None: ...

    def reset(self) -> None: ...


class ContactDetector(Protocol):
    def update(
        self, track: BallTrack | None, timestamp: float, finished: list[BallTrack] | None = None
    ) -> list[ContactEvent]: ...

    def reset(self) -> None: ...

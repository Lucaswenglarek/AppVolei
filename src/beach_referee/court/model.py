"""Modelo da quadra e calibração câmera -> quadra.

Sistema de coordenadas da quadra (metros), visto pela câmera na lateral:

        (0,W) ------------- (L/2,W) ------------- (L,W)     <- lateral distante
          |                    |                    |
          |   lado ESQUERDO    |    lado DIREITO    |
          |                  rede                   |
        (0,0) ------------- (L/2,0) ------------- (L,0)     <- lateral próxima da câmera

x = comprimento (0..L, padrão 16 m), y = largura (0..W, padrão 8 m).
As dimensões oficiais são medidas pela borda externa das linhas, portanto as
linhas fazem parte da quadra: bola sobre a linha = dentro.

Ordem dos cliques na imagem:
  1. canto próximo-esquerdo  (0, 0)
  2. canto próximo-direito   (L, 0)
  3. canto distante-direito  (L, W)
  4. canto distante-esquerdo (0, W)
  5. (opcional) base da rede na lateral próxima  (L/2, 0)
  6. (opcional) base da rede na lateral distante (L/2, W)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import numpy as np

from beach_referee.court.geometry import (
    HomographyError,
    apply_homography,
    compute_homography,
    polygon_is_convex,
)

STANDARD_LENGTH = 16.0
STANDARD_WIDTH = 8.0
# Raio aproximado da "pegada" da bola na areia ao tocar o solo. A bola tem ~10,5 cm
# de raio, mas a área de contato é menor. Valor configurável e a ser ajustado na
# Fase 5 com dados reais.
DEFAULT_CONTACT_RADIUS = 0.05


class CalibrationError(ValueError):
    pass


class LineCall(str, Enum):
    IN = "in"
    OUT = "out"


@dataclass
class PositionCall:
    x: float
    y: float
    call: LineCall
    side: str  # "left" | "right" (visto pela câmera)
    distance_to_boundary: float  # metros; positivo = dentro, negativo = fora
    near_line: bool  # dentro da faixa de incerteza -> candidato a revisão humana

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": round(self.x, 3),
            "y": round(self.y, 3),
            "call": self.call.value,
            "side": self.side,
            "distance_to_boundary": round(self.distance_to_boundary, 3),
            "near_line": self.near_line,
        }


def signed_distance_to_court(x: float, y: float, length: float, width: float) -> float:
    """Distância (m) até a borda externa da quadra: >0 dentro, <0 fora."""
    if 0.0 <= x <= length and 0.0 <= y <= width:
        return min(x, length - x, y, width - y)
    dx = max(0.0 - x, 0.0, x - length)
    dy = max(0.0 - y, 0.0, y - width)
    return -math.hypot(dx, dy)


def classify_court_point(
    x: float,
    y: float,
    length: float = STANDARD_LENGTH,
    width: float = STANDARD_WIDTH,
    contact_radius: float = DEFAULT_CONTACT_RADIUS,
    uncertainty: float = 0.0,
) -> PositionCall:
    """Decide dentro/fora para um ponto de contato em coordenadas da quadra.

    A bola é considerada DENTRO se qualquer parte da área de contato toca a
    quadra, incluindo as linhas. `uncertainty` (m) marca lances muito próximos
    da linha para revisão.
    """
    d = signed_distance_to_court(x, y, length, width)
    margin = d + contact_radius  # >= 0 => toca a quadra ou a linha
    call = LineCall.IN if margin >= 0 else LineCall.OUT
    near = abs(margin) <= uncertainty
    side = "left" if x < length / 2 else "right"
    return PositionCall(x, y, call, side, d, near)


@dataclass
class CourtCalibration:
    name: str
    image_size: tuple[int, int]  # (largura, altura) da imagem usada na marcação
    corners: list[tuple[float, float]]
    net: list[tuple[float, float]] | None = None
    length: float = STANDARD_LENGTH
    width: float = STANDARD_WIDTH
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def __post_init__(self) -> None:
        self.corners = [(float(x), float(y)) for x, y in self.corners]
        if self.net:
            self.net = [(float(x), float(y)) for x, y in self.net]
        self.image_size = (int(self.image_size[0]), int(self.image_size[1]))
        if len(self.corners) != 4:
            raise CalibrationError("Marque exatamente 4 cantos da quadra")
        if self.net is not None and len(self.net) not in (0, 2):
            raise CalibrationError("A rede deve ser marcada com 2 pontos (base em cada lateral)")
        if self.length <= 0 or self.width <= 0:
            raise CalibrationError("Dimensões da quadra inválidas")
        if self.image_size[0] <= 0 or self.image_size[1] <= 0:
            raise CalibrationError("Tamanho de imagem inválido")
        if not polygon_is_convex(self.corners):
            raise CalibrationError(
                "Os 4 cantos não formam um quadrilátero convexo. Verifique a ordem: "
                "próximo-esquerdo, próximo-direito, distante-direito, distante-esquerdo"
            )
        img_pts, court_pts = self._correspondences()
        try:
            self._H_img_to_court = compute_homography(img_pts, court_pts)
            self._H_court_to_img = np.linalg.inv(self._H_img_to_court)
        except (HomographyError, np.linalg.LinAlgError) as e:
            raise CalibrationError(f"Não foi possível calcular a perspectiva: {e}") from e

    # ------------------------------------------------------------------ geometria
    def _court_corners(self) -> list[tuple[float, float]]:
        L, W = self.length, self.width
        return [(0.0, 0.0), (L, 0.0), (L, W), (0.0, W)]

    def _correspondences(self):
        img = list(self.corners)
        court = self._court_corners()
        if self.net:
            img += list(self.net)
            court += [(self.length / 2, 0.0), (self.length / 2, self.width)]
        return img, court

    def camera(self):
        """Câmera 3D estimada desta calibração (ou None se a perspectiva não permitir)."""
        if not hasattr(self, "_camera"):
            from beach_referee.court.camera import CameraModel, CameraModelError

            try:
                self._camera = CameraModel.from_homography(self._H_court_to_img, self.image_size)
            except (CameraModelError, np.linalg.LinAlgError):
                self._camera = None
        return self._camera

    @property
    def homography(self) -> np.ndarray:
        """Matriz imagem -> quadra."""
        return self._H_img_to_court.copy()

    def image_to_court(self, pt: tuple[float, float]) -> tuple[float, float]:
        x, y = apply_homography(self._H_img_to_court, pt)
        return float(x), float(y)

    def court_to_image(self, pt: tuple[float, float]) -> tuple[float, float]:
        x, y = apply_homography(self._H_court_to_img, pt)
        return float(x), float(y)

    def classify_image_point(
        self,
        pt: tuple[float, float],
        contact_radius: float = DEFAULT_CONTACT_RADIUS,
        uncertainty: float = 0.0,
    ) -> PositionCall:
        x, y = self.image_to_court(pt)
        return classify_court_point(x, y, self.length, self.width, contact_radius, uncertainty)

    def reprojection_error(self) -> dict[str, float]:
        """Erro (px) entre os pontos marcados e a reprojeção do modelo.

        Com apenas 4 pontos o erro é ~0 (solução exata). Com os 2 pontos da rede,
        um erro alto indica marcação imprecisa ou lente com distorção forte.
        """
        img, court = self._correspondences()
        proj = apply_homography(self._H_court_to_img, court)
        errs = np.linalg.norm(proj - np.asarray(img), axis=1)
        return {"mean_px": float(errs.mean()), "max_px": float(errs.max())}

    def meters_per_pixel_at(self, pt: tuple[float, float]) -> float:
        """Resolução aproximada (m/px) num ponto da imagem: útil p/ estimar incerteza."""
        a = np.asarray(self.image_to_court(pt))
        b = np.asarray(self.image_to_court((pt[0] + 1.0, pt[1])))
        c = np.asarray(self.image_to_court((pt[0], pt[1] + 1.0)))
        return float(max(np.linalg.norm(b - a), np.linalg.norm(c - a)))

    def scaled_to(self, width: int, height: int) -> CourtCalibration:
        """Mesma calibração para outra resolução da mesma câmera (mesmo enquadramento)."""
        sx = width / self.image_size[0]
        sy = height / self.image_size[1]
        if abs(sx - 1) < 1e-9 and abs(sy - 1) < 1e-9:
            return self
        return CourtCalibration(
            name=self.name,
            image_size=(width, height),
            corners=[(x * sx, y * sy) for x, y in self.corners],
            net=[(x * sx, y * sy) for x, y in self.net] if self.net else None,
            length=self.length,
            width=self.width,
            created_at=self.created_at,
        )

    def overlay_lines(self, grid_step: float = 1.0) -> dict[str, list[list[list[float]]]]:
        """Segmentos (em pixels) para desenhar a quadra sobre a imagem."""
        L, W = self.length, self.width

        def seg(a, b):
            pa = self.court_to_image(a)
            pb = self.court_to_image(b)
            return [[round(pa[0], 1), round(pa[1], 1)], [round(pb[0], 1), round(pb[1], 1)]]

        outline = [
            seg((0, 0), (L, 0)),
            seg((L, 0), (L, W)),
            seg((L, W), (0, W)),
            seg((0, W), (0, 0)),
        ]
        net = [seg((L / 2, -0.5), (L / 2, W + 0.5))]
        grid = []
        if grid_step > 0:
            x = grid_step
            while x < L - 1e-6:
                if abs(x - L / 2) > 1e-6:
                    grid.append(seg((x, 0), (x, W)))
                x += grid_step
            y = grid_step
            while y < W - 1e-6:
                grid.append(seg((0, y), (L, y)))
                y += grid_step
        return {"outline": outline, "net": net, "grid": grid}

    # ------------------------------------------------------------- serialização
    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "image_size": list(self.image_size),
            "corners": [list(p) for p in self.corners],
            "net": [list(p) for p in self.net] if self.net else None,
            "length": self.length,
            "width": self.width,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CourtCalibration:
        return cls(
            name=d["name"],
            image_size=tuple(d["image_size"]),
            corners=[tuple(p) for p in d["corners"]],
            net=[tuple(p) for p in d["net"]] if d.get("net") else None,
            length=float(d.get("length", STANDARD_LENGTH)),
            width=float(d.get("width", STANDARD_WIDTH)),
            created_at=d.get("created_at") or datetime.now(timezone.utc).isoformat(),
        )

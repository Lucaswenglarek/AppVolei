"""Detector clássico de bola (sem rede neural): referência e plano B.

1. Subtração de fundo (MOG2) separa o que se move (bola, jogadores) da areia
   parada. As sombras são classificadas pelo próprio MOG2 e descartadas, o que
   evita juntar a bola com a sombra perto do contato com a areia.
2. Cada região em movimento vira candidata se tiver tamanho de bola (faixa de
   raio calculada pela calibração da quadra) e formato aproximadamente
   circular. Corpos de jogadores (altos e retangulares) e sombras (achatadas)
   são rejeitados pelo formato.
3. As candidatas recebem uma pontuação. A decisão final sobre qual é a bola
   fica com o rastreador, que exige movimento consistente.

Limitações: bola parada não é detectada (vira fundo); bola encostada em um
jogador forma uma região só e é perdida (o rastreador prevê a posição);
câmera que se mexe invalida o fundo. O detector YOLO/ONNX (vision/onnx_detector)
resolve parte disso e pode substituí-lo sem mudar o resto do sistema.
"""

from __future__ import annotations

import math

import cv2
import numpy as np

from beach_referee.vision.interfaces import BallDetection


class ClassicBallDetector:
    name = "classic"

    def __init__(
        self,
        max_width: int = 1280,
        history: int = 300,
        var_threshold: float = 24.0,
        min_fill: float = 0.45,
        max_aspect: float = 2.6,
        max_candidates: int = 8,
        max_extent: float = 0.92,
    ) -> None:
        self.max_extent = max_extent
        self.max_width = max_width
        self.history = history
        self.var_threshold = var_threshold
        self.min_fill = min_fill
        self.max_aspect = max_aspect
        self.max_candidates = max_candidates
        self.radius_range: tuple[float, float] | None = None
        self._shape: tuple[int, int] | None = None
        self._kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        self.reset()

    def reset(self) -> None:
        self._mog = cv2.createBackgroundSubtractorMOG2(
            history=self.history, varThreshold=self.var_threshold, detectShadows=True
        )
        self.last_mask: np.ndarray | None = None

    def configure(self, width: int, height: int, radius_range: tuple[float, float] | None) -> None:
        """Faixa de raio esperada (px, na imagem original). None = padrão pela largura."""
        if radius_range is None:
            radius_range = (0.0025 * width, 0.02 * width)
        self.radius_range = (max(1.5, radius_range[0]), max(radius_range[0] + 1, radius_range[1]))
        if self._shape != (width, height):
            self._shape = (width, height)
            self.reset()

    def detect(self, image: np.ndarray, timestamp: float, frame_seq: int) -> list[BallDetection]:
        h, w = image.shape[:2]
        if self.radius_range is None or self._shape != (w, h):
            # Resolução mudou (ou nunca configurado): faixa padrão até o pipeline reconfigurar.
            self.configure(w, h, None)
        scale = min(1.0, self.max_width / w)
        small = cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else image

        fg = self._mog.apply(small)
        # 255 = primeiro plano, 127 = sombra (descartada)
        _, fg = cv2.threshold(fg, 200, 255, cv2.THRESH_BINARY)
        fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, self._kernel)
        self.last_mask = fg

        r_min, r_max = (r * scale for r in self.radius_range)  # type: ignore[misc]
        area_min = math.pi * r_min * r_min * 0.45
        area_max = math.pi * r_max * r_max * 1.6

        n, _, stats, centroids = cv2.connectedComponentsWithStats(fg, connectivity=8)
        out: list[BallDetection] = []
        for i in range(1, n):
            area = float(stats[i, cv2.CC_STAT_AREA])
            if area < area_min or area > area_max:
                continue
            bw, bh = float(stats[i, cv2.CC_STAT_WIDTH]), float(stats[i, cv2.CC_STAT_HEIGHT])
            aspect = max(bw, bh) / max(1.0, min(bw, bh))
            if aspect > self.max_aspect:
                continue
            # Preenchimento: área / área do círculo cujo diâmetro é o maior lado.
            # Disco ~0,8-1,0; elipse 2:1 ~0,5; retângulo 1:4 (corpo) ~0,3.
            fill = area / (math.pi * (max(bw, bh) / 2.0) ** 2)
            if fill < self.min_fill:
                continue
            # Retangularidade: disco ocupa ~78% da caixa; tronco/bloco ~100%.
            extent = area / max(1.0, bw * bh)
            if extent > self.max_extent:
                continue
            radius = math.sqrt(area / math.pi)
            if not (r_min <= radius <= r_max):
                continue
            fill_score = min(1.0, fill / 0.85)
            aspect_score = 1.0 / aspect
            round_score = max(0.0, 1.0 - abs(extent - 0.785) * 3.0)
            size_mid = 0.5 * (r_min + r_max)
            size_score = max(0.0, 1.0 - abs(radius - size_mid) / (r_max - r_min + 1e-6))
            score = 0.35 * fill_score + 0.25 * aspect_score + 0.25 * round_score + 0.15 * size_score
            cx, cy = centroids[i]
            out.append(
                BallDetection(
                    x=float(cx / scale),
                    y=float(cy / scale),
                    radius=float(radius / scale),
                    score=float(round(score, 3)),
                    timestamp=timestamp,
                    frame_seq=frame_seq,
                )
            )
        out.sort(key=lambda d: d.score, reverse=True)
        return out[: self.max_candidates]

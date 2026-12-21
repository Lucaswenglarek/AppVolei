"""Detector de bola com rede neural (YOLO exportado para ONNX).

Executa com ONNX Runtime (licença MIT) em CPU, GPU NVIDIA ou Apple, sem
depender do pacote de treino. Instale com: pip install -e ".[onnx]"

Caminho rápido para testar: o YOLO pré-treinado no COCO já reconhece a
classe 32 ("sports ball"). Exportar uma vez (numa máquina com `ultralytics`,
licença AGPL-3.0, ou no Google Colab):

    from ultralytics import YOLO
    YOLO("yolov8n.pt").export(format="onnx", imgsz=640)

e apontar `onnx_model_path` nas configurações para o arquivo `.onnx`.
Para precisão real em vôlei de praia, treinar com clipes gravados pelo
próprio sistema (ver docs/ROADMAP.md, Fase 2e).

Formato de saída suportado: YOLOv8/YOLO11 "detect", tensor (1, 4 + nc, N)
com caixas (cx, cy, w, h) em pixels da entrada e pontuações por classe.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from beach_referee.vision.interfaces import BallDetection

COCO_SPORTS_BALL = 32


def letterbox(image: np.ndarray, size: int) -> tuple[np.ndarray, float, tuple[float, float]]:
    """Redimensiona mantendo a proporção e completa com cinza (padrão YOLO)."""
    h, w = image.shape[:2]
    scale = min(size / w, size / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    px, py = (size - nw) / 2, (size - nh) / 2
    canvas[int(py) : int(py) + nh, int(px) : int(px) + nw] = resized
    return canvas, scale, (int(px), int(py))


def decode_yolo_output(
    output: np.ndarray,
    class_id: int,
    conf_threshold: float,
    scale: float,
    pad: tuple[float, float],
    max_det: int = 8,
    iou_threshold: float = 0.5,
) -> list[tuple[float, float, float, float]]:
    """Converte a saída (1, 4+nc, N) em [(cx, cy, raio, score)] na imagem original."""
    out = np.asarray(output)
    if out.ndim == 3:
        out = out[0]
    if out.shape[0] > out.shape[1]:  # alguns exportadores entregam (N, 4+nc); N (8400) >> 4+nc
        out = out.T
    if class_id + 4 >= out.shape[0]:
        raise ValueError(f"Modelo não tem a classe {class_id}")
    boxes = out[:4].T
    scores = out[4 + class_id]
    keep = scores >= conf_threshold
    boxes, scores = boxes[keep], scores[keep]
    if len(scores) == 0:
        return []
    order = np.argsort(-scores)
    boxes, scores = boxes[order], scores[order]
    # NMS simples (poucas caixas para uma única classe)
    selected: list[int] = []
    for i in range(len(scores)):
        cx, cy, bw, bh = boxes[i]
        ok = True
        for j in selected:
            if _iou(boxes[i], boxes[j]) > iou_threshold:
                ok = False
                break
        if ok:
            selected.append(i)
        if len(selected) >= max_det:
            break
    result = []
    for i in selected:
        cx, cy, bw, bh = boxes[i]
        x = (cx - pad[0]) / scale
        y = (cy - pad[1]) / scale
        r = 0.25 * (bw + bh) / scale
        result.append((float(x), float(y), float(r), float(scores[i])))
    return result


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    ax0, ay0, ax1, ay1 = a[0] - a[2] / 2, a[1] - a[3] / 2, a[0] + a[2] / 2, a[1] + a[3] / 2
    bx0, by0, bx1, by1 = b[0] - b[2] / 2, b[1] - b[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2
    iw = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    ih = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return float(inter / union) if union > 0 else 0.0


class OnnxBallDetector:
    name = "onnx"

    def __init__(
        self,
        model_path: str | Path,
        class_id: int = COCO_SPORTS_BALL,
        conf_threshold: float = 0.25,
        input_size: int = 640,
        providers: list[str] | None = None,
    ) -> None:
        try:
            import onnxruntime as ort
        except ImportError as e:  # pragma: no cover - depende de instalação opcional
            raise RuntimeError('onnxruntime não instalado. Rode: pip install -e ".[onnx]"') from e
        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(f"Modelo não encontrado: {path}")
        self.session = ort.InferenceSession(str(path), providers=providers or ort.get_available_providers())
        self.input_name = self.session.get_inputs()[0].name
        self.class_id = class_id
        self.conf_threshold = conf_threshold
        self.input_size = input_size
        self.radius_range: tuple[float, float] | None = None

    def configure(self, width: int, height: int, radius_range: tuple[float, float] | None) -> None:
        self.radius_range = radius_range

    def reset(self) -> None:
        pass

    def detect(self, image: np.ndarray, timestamp: float, frame_seq: int) -> list[BallDetection]:
        img, scale, pad = letterbox(image, self.input_size)
        blob = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        output = self.session.run(None, {self.input_name: blob})[0]
        dets = decode_yolo_output(output, self.class_id, self.conf_threshold, scale, pad)
        out = []
        for x, y, r, s in dets:
            if self.radius_range and not (0.5 * self.radius_range[0] <= r <= 1.5 * self.radius_range[1]):
                continue
            out.append(BallDetection(x, y, r, s, timestamp, frame_seq))
        return out

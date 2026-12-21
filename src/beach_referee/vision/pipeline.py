"""Pipeline de análise: quadros da câmera -> detector -> rastreador -> trajetórias.

Roda numa thread própria, separada da captura: se a análise ficar mais lenta
que a câmera, quadros são descartados (e contados), mas a captura e a
interface nunca travam. `process()` também é usado de forma síncrona pelas
ferramentas offline (avaliação e análise de vídeos gravados).
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import cv2
import numpy as np

from beach_referee.court import CourtCalibration
from beach_referee.referee import RefereeEngine
from beach_referee.vision.contact import ContactDetector
from beach_referee.vision.interfaces import (
    BallDetection,
    BallDetector,
    ContactEvent,
    RefereeDecision,
    TrackPoint,
)
from beach_referee.vision.overlay import draw_analysis, draw_contacts
from beach_referee.vision.tracker import BallTracker
from beach_referee.vision.trajectories import TrajectoryRecorder

log = logging.getLogger(__name__)
BALL_RADIUS_M = 0.105


def radius_range_from_calibration(cal: CourtCalibration, width: int, height: int) -> tuple[float, float]:
    """Faixa de raio (px) da bola, usando a escala da quadra perto e longe da câmera."""
    cal = cal.scaled_to(width, height)
    L, W = cal.length, cal.width
    radii = []
    for x, y in [(0, 0), (L / 2, 0), (L, 0), (0, W), (L / 2, W), (L, W), (L / 2, W / 2)]:
        a = np.asarray(cal.court_to_image((x - 0.5, y)))
        b = np.asarray(cal.court_to_image((x + 0.5, y)))
        px_per_m = float(np.linalg.norm(b - a))
        radii.append(BALL_RADIUS_M * px_per_m)
    # Bola fora da quadra, mais perto da câmera, aparece maior; mais longe, menor.
    return 0.65 * min(radii), 1.7 * max(radii)


class FrameClock:
    """Suaviza os instantes de captura de câmeras ao vivo.

    O relógio do sistema marca quando o quadro CHEGOU, com variação de vários
    milissegundos (no Windows, até ~15 ms). Para o ajuste físico da trajetória
    isso é ruído grande; a câmera, porém, captura em intervalo fixo. Uma reta
    (instante x número do quadro) sobre os últimos quadros recupera esse ritmo.
    Saltos grandes (quadros perdidos pela câmera, pausa) reiniciam o ajuste.
    """

    def __init__(self, window: int = 90, max_error_s: float = 0.05) -> None:
        self.window = window
        self.max_error_s = max_error_s
        self._pts: deque[tuple[int, float]] = deque(maxlen=window)

    def reset(self) -> None:
        self._pts.clear()

    def __call__(self, seq: int, t_raw: float) -> float:
        pts = self._pts
        if pts and (seq <= pts[-1][0] or seq - pts[-1][0] > 5):
            pts.clear()
        pts.append((seq, t_raw))
        if len(pts) < 10:
            return t_raw
        s = np.array([p[0] for p in pts], float)
        t = np.array([p[1] for p in pts], float)
        b, a = np.polyfit(s - s[-1], t, 1)
        if b <= 0:
            return t_raw
        est = a  # reta avaliada no quadro atual
        if abs(est - t_raw) > self.max_error_s:
            pts.clear()
            pts.append((seq, t_raw))
            return t_raw
        return float(est)


class AnalysisPipeline:
    def __init__(
        self,
        detector: BallDetector,
        tracker: BallTracker | None = None,
        recorder: TrajectoryRecorder | None = None,
        calibration_getter: Callable[[], CourtCalibration | None] = lambda: None,
        meta_getter: Callable[[], dict[str, Any]] = dict,
        queue_size: int = 4,
        contact_detector: ContactDetector | None = None,
        on_contact: Callable[[ContactEvent, np.ndarray | None], None] | None = None,
        referee: RefereeEngine | None = None,
        on_decision: Callable[[RefereeDecision], None] | None = None,
    ) -> None:
        self.detector = detector
        self.tracker = tracker or BallTracker()
        self.contacts = contact_detector or ContactDetector()
        self._on_contact = on_contact
        self.referee = referee or RefereeEngine()
        self._on_decision = on_decision
        self._latest_contacts: deque[tuple[float, ContactEvent]] = deque(maxlen=5)
        # recortes em resolução cheia em volta da bola, para a imagem do contato
        self._crops: deque[tuple[float, int, int, int, np.ndarray]] = deque()
        self.crop_buffer_s = 0.9
        self.clock = FrameClock()
        self.recorder = recorder or TrajectoryRecorder(None)
        self._calibration_getter = calibration_getter
        self._meta_getter = meta_getter
        self._config_key: tuple | None = None
        self.radius_range: tuple[float, float] | None = None

        self._queue: queue.Queue = queue.Queue(maxsize=queue_size)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._proc_lock = threading.Lock()  # process() e reset() nunca ao mesmo tempo
        self.enabled = False
        self.review_threshold = 0.85

        self._processed = 0
        self._dropped = 0
        self._proc_ms = 0.0
        self._latency_ms = 0.0
        self._times: deque[float] = deque(maxlen=120)
        self._with_det: deque[int] = deque(maxlen=120)
        self._latest_dets: list[BallDetection] = []
        self._latest_trail: list[TrackPoint] = []
        self._latest_pred: tuple[float, float] | None = None
        self._latest_summary: dict[str, Any] | None = None
        self._last_seq = -1
        self._last_ts: float | None = None

    # ---------------------------------------------------------- processamento
    def _configure(self, w: int, h: int) -> None:
        cal = self._calibration_getter()
        key = (w, h, id(cal), cal.created_at if cal else None)
        if key == self._config_key:
            return
        self._config_key = key
        rr = None
        if cal is not None:
            try:
                rr = radius_range_from_calibration(cal, w, h)
            except Exception:  # noqa: BLE001
                log.warning("Não foi possível calcular a faixa de raio pela calibração", exc_info=True)
        self.radius_range = rr
        self.detector.configure(w, h, rr)
        self.tracker.set_frame_width(w)
        self.contacts.configure(cal, w, h)
        self.referee.configure(cal, w, h)
        log.info("Análise configurada para %dx%d; raio da bola: %s px", w, h, rr or "padrão")

    def process(self, image: np.ndarray, timestamp: float, frame_seq: int, capture_ts: float | None = None) -> dict:
        with self._proc_lock:
            return self._process(image, timestamp, frame_seq, capture_ts)

    def _process(self, image: np.ndarray, timestamp: float, frame_seq: int, capture_ts: float | None) -> dict:
        h, w = image.shape[:2]
        self._configure(w, h)
        t0 = time.perf_counter()
        dets = self.detector.detect(image, timestamp, frame_seq)
        track = self.tracker.update(dets, timestamp, frame_seq)
        finished = self.tracker.pop_finished()
        self._keep_crop(image, timestamp, track)
        contacts = self.contacts.update(track, timestamp, finished)
        for fin in finished:
            meta = {"frame_size": [w, h], **(self._meta_getter() or {})}
            meta["contacts"] = [
                c.to_dict() for c in self.contacts.events if c.evidence.get("track_id") == fin.track_id
            ]
            self.recorder.add(fin, meta)
        for c in contacts:
            with self._lock:
                self._latest_contacts.append((time.monotonic(), c))
            if self._on_contact is not None:
                try:
                    self._on_contact(c, self.contact_snapshot(c))
                except Exception:  # noqa: BLE001
                    log.exception("Falha ao registrar o contato %s", c.id)
        self._last_ts = timestamp
        decisions = self.referee.update(track, timestamp, finished, contacts)
        for d in decisions:
            if self._on_decision is not None:
                try:
                    self._on_decision(d)
                except Exception:  # noqa: BLE001
                    log.exception("Falha ao aplicar a decisão %s", d.id)
        proc_ms = (time.perf_counter() - t0) * 1000
        now = time.monotonic()
        with self._lock:
            self._processed += 1
            self._proc_ms = proc_ms if self._processed == 1 else 0.9 * self._proc_ms + 0.1 * proc_ms
            if capture_ts is not None:
                lat = (now - capture_ts) * 1000
                self._latency_ms = lat if self._processed == 1 else 0.9 * self._latency_ms + 0.1 * lat
            self._times.append(now)
            self._with_det.append(1 if dets else 0)
            self._latest_dets = dets
            self._latest_trail = list(track.points[-45:]) if track else []
            self._latest_pred = track.predicted if track else None
            self._latest_summary = track.summary() if track else None
            self._last_seq = frame_seq
        return {"detections": dets, "track": track, "contacts": contacts, "decisions": decisions}

    # ------------------------------------------------------ imagem do contato
    def _keep_crop(self, image: np.ndarray, timestamp: float, track) -> None:
        while self._crops and timestamp - self._crops[0][0] > self.crop_buffer_s:
            self._crops.popleft()
        if track is None or not track.points:
            return
        h, w = image.shape[:2]
        size = max(160, int(0.22 * w))
        last = track.points[-1]
        x0 = int(min(max(0, last.x - size / 2), max(0, w - size)))
        y0 = int(min(max(0, last.y - size / 2), max(0, h - size)))
        self._crops.append((timestamp, track.track_id, x0, y0, image[y0:y0 + size, x0:x0 + size].copy()))

    def contact_snapshot(self, c: ContactEvent) -> np.ndarray | None:
        """Até 3 recortes (antes, no e depois do contato) lado a lado, com linhas e marca."""
        u, v = c.image_point
        tid = c.evidence.get("track_id")
        crops = [
            k for k in self._crops
            if k[1] == tid and k[2] <= u < k[2] + k[4].shape[1] and k[3] <= v < k[3] + k[4].shape[0]
        ]
        if not crops:
            return None
        before = [k for k in crops if k[0] <= c.timestamp]
        after = [k for k in crops if k[0] > c.timestamp]
        chosen = (before[-1:] + after[:2]) if before else after[:3]
        cal = self._calibration_getter()
        lines = None
        if cal is not None and self._config_key is not None:
            try:
                lines = cal.scaled_to(self._config_key[0], self._config_key[1]).overlay_lines(grid_step=0)
            except Exception:  # noqa: BLE001
                lines = None
        tiles = []
        for t, _, x0, y0, img in chosen:
            tile = img.copy()
            th = max(1, tile.shape[1] // 200)
            if lines:
                for a, b in lines["outline"] + lines["net"]:
                    cv2.line(tile, (int(a[0] - x0), int(a[1] - y0)), (int(b[0] - x0), int(b[1] - y0)),
                             (0, 255, 255), th, cv2.LINE_AA)
            cv2.drawMarker(tile, (int(u - x0), int(v - y0)), (40, 40, 255), cv2.MARKER_CROSS, 8 * th, th, cv2.LINE_AA)
            dt = (t - c.timestamp) * 1000
            cv2.putText(tile, f"{dt:+.0f} ms", (6, 18 * th), cv2.FONT_HERSHEY_SIMPLEX, 0.5 * th,
                        (255, 255, 255), th, cv2.LINE_AA)
            tiles.append(tile)
        hmax = max(t.shape[0] for t in tiles)
        tiles = [
            cv2.copyMakeBorder(t, 0, hmax - t.shape[0], 0, 4, cv2.BORDER_CONSTANT, value=(20, 20, 20)) for t in tiles
        ]
        return np.hstack(tiles)

    # ------------------------------------------------------------ arbitragem
    def start_rally(self) -> bool:
        """Operador avisa que o rali começou (quando o saque não foi reconhecido)."""
        with self._proc_lock:
            if self._last_ts is None:
                return False
            self.referee.start_rally(self._last_ts, "manual")
            return True

    def end_rally(self, reason: str) -> None:
        with self._proc_lock:
            if self.referee.state == "live":
                self.referee._end_rally(self._last_ts or 0.0, reason)

    def referee_status(self) -> dict[str, Any]:
        with self._proc_lock:
            return self.referee.status()

    def latest_contacts(self, max_age_s: float = 3.0) -> list[ContactEvent]:
        now = time.monotonic()
        with self._lock:
            return [c for t, c in self._latest_contacts if now - t <= max_age_s]

    # --------------------------------------------------------- modo ao vivo
    def on_frame(self, frame) -> None:
        """Listener do CameraManager (thread de captura): só enfileira."""
        if not self.enabled:
            return
        try:
            self._queue.put_nowait(frame)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            with self._lock:
                self._dropped += 1
            try:
                self._queue.put_nowait(frame)
            except queue.Full:
                pass

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            self.enabled = True
            return
        self._stop.clear()
        self.enabled = True
        self._thread = threading.Thread(target=self._worker, name="analysis", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.enabled = False
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None
        self.reset()

    def reset(self) -> None:
        """Reinicia detector e rastreador (ex.: câmera trocada)."""
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        with self._proc_lock:
            self.detector.reset()
            self.tracker.reset()
            self.contacts.reset()
            self.referee.reset()
            self._crops.clear()
            self.clock.reset()
        with self._lock:
            self._latest_dets, self._latest_trail = [], []
            self._latest_pred, self._latest_summary = None, None
            self._config_key = None

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                frame = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                media_ts = getattr(frame, "media_ts", None)
                ts = media_ts if media_ts is not None else self.clock(frame.seq, frame.timestamp)
                self.process(frame.image, ts, frame.seq, capture_ts=frame.timestamp)
            except Exception:  # noqa: BLE001 - a análise nunca derruba o sistema
                log.exception("Erro na análise do quadro %s", getattr(frame, "seq", "?"))

    # --------------------------------------------------------------- leitura
    def status(self) -> dict[str, Any]:
        with self._lock:
            times = list(self._times)
            fps = (len(times) - 1) / (times[-1] - times[0]) if len(times) > 1 and times[-1] > times[0] else 0.0
            if times and time.monotonic() - times[-1] > 2.0:
                fps = 0.0
            det_rate = sum(self._with_det) / len(self._with_det) if self._with_det else 0.0
            total = self._processed + self._dropped
            return {
                "enabled": self.enabled,
                "detector": getattr(self.detector, "name", type(self.detector).__name__),
                "processed": self._processed,
                "dropped": self._dropped,
                "drop_rate": round(self._dropped / total, 3) if total else 0.0,
                "processing_fps": round(fps, 1),
                "processing_ms": round(self._proc_ms, 1),
                "latency_ms": round(self._latency_ms, 1),
                "frames_with_candidates": round(det_rate, 3),
                "candidates": len(self._latest_dets),
                "radius_range": [round(r, 1) for r in self.radius_range] if self.radius_range else None,
                "track": self._latest_summary,
                "trajectories": self.recorder.count,
                "contacts_detected": len(self.contacts.events),
                "contact_candidates_rejected": self.contacts.candidates_rejected,
                "camera_3d": self.contacts.cam is not None,
            }

    def draw(self, img: np.ndarray, show_candidates: bool = True) -> np.ndarray:
        with self._lock:
            dets, trail, pred, summ = self._latest_dets, self._latest_trail, self._latest_pred, self._latest_summary
        status = None
        if self.enabled:
            if summ:
                spd = summ["speed_px_s"]
                status = f"Bola #{summ['track_id']} {'(prevista)' if summ['status'] == 'coasting' else ''} {spd:.0f} px/s"
            else:
                status = "Procurando a bola..."
        draw_analysis(img, dets, trail, pred, status, show_candidates)
        draw_contacts(img, self.latest_contacts(), self.review_threshold)
        return img


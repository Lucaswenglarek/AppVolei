"""Gerenciador de câmera: captura em thread dedicada, reconexão automática,
medição de FPS, detecção de perda de sinal e avaliação de qualidade.

Os módulos de análise (Fases 2-4) recebem frames através de
`add_frame_listener`, sem acoplamento com o tipo de câmera.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

import numpy as np

from beach_referee.video.base import CameraConfig, SourceError, SourceWaiting, VideoSource
from beach_referee.video.factory import create_source
from beach_referee.video.health import FrameQuality, assess_frame, stream_issues

log = logging.getLogger(__name__)


class CameraState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    WAITING = "waiting"  # à espera de alguém filmar; não é erro
    SIGNAL_LOST = "signal_lost"
    ENDED = "ended"  # fim do arquivo de vídeo
    ERROR = "error"


@dataclass
class Frame:
    image: np.ndarray
    seq: int
    timestamp: float  # time.monotonic() da captura
    # Instante do quadro no próprio vídeo (arquivo, simulação): exato, sem a variação
    # do relógio do sistema. Também no celular, que informa a captura. None nas outras câmeras.
    media_ts: float | None = None


FrameListener = Callable[[Frame], None]


class CameraManager:
    def __init__(
        self,
        source_factory: Callable[[CameraConfig], VideoSource] = create_source,
        signal_timeout: float = 2.0,
        reconnect_delay: float = 2.0,
        quality_interval: float = 1.0,
    ) -> None:
        self._factory = source_factory
        self.signal_timeout = signal_timeout
        self.reconnect_delay = reconnect_delay
        self.quality_interval = quality_interval

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._config: CameraConfig | None = None
        self._source: VideoSource | None = None

        self._state = CameraState.DISCONNECTED
        self._message = "Nenhuma câmera conectada"
        self._latest: Frame | None = None
        self._seq = 0
        self._fps = 0.0
        self._quality: FrameQuality | None = None
        self._reconnects = 0
        self._logged: tuple[CameraState, str] | None = None
        self._connected_since: float | None = None
        self._listeners: list[FrameListener] = []

    # ---------------------------------------------------------------- controle
    def connect(self, config: CameraConfig) -> None:
        self.disconnect()
        with self._lock:
            self._config = config
            self._state = CameraState.CONNECTING
            self._logged = None
            self._message = "Conectando..."
            self._latest = None
            self._fps = 0.0
            self._quality = None
            self._reconnects = 0
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="camera-capture", daemon=True)
        self._thread.start()

    def disconnect(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=5)
        self._thread = None
        with self._lock:
            self._state = CameraState.DISCONNECTED
            self._message = "Nenhuma câmera conectada"
            self._latest = None

    def add_frame_listener(self, fn: FrameListener) -> None:
        self._listeners.append(fn)

    def remove_frame_listener(self, fn: FrameListener) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    # ---------------------------------------------------------------- leitura
    def latest_frame(self) -> Frame | None:
        with self._lock:
            return self._latest

    @property
    def config(self) -> CameraConfig | None:
        return self._config

    @property
    def source(self) -> VideoSource | None:
        return self._source

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._state
            message = self._message
            latest = self._latest
            now = time.monotonic()
            age = (now - latest.timestamp) if latest else None
            # Watchdog: algumas câmeras RTSP travam dentro de read() sem retornar erro.
            if state == CameraState.CONNECTED and (age is None or age > self.signal_timeout):
                if self._connected_since and now - self._connected_since > self.signal_timeout:
                    state = CameraState.SIGNAL_LOST
                    message = "Sem imagens da câmera (perda de sinal)"
            issues: list[str] = []
            resolution = None
            if latest is not None:
                h, w = latest.image.shape[:2]
                resolution = [w, h]
                issues += stream_issues(w, h, self._fps if self._fps > 0 else None)
            if self._quality:
                issues += self._quality.issues
            return {
                "state": state.value,
                "message": message,
                "config": self._public_config(),
                "description": self._source.description if self._source else None,
                "fps": round(self._fps, 1),
                "resolution": resolution,
                "frames": self._seq,
                "last_frame_age": round(age, 3) if age is not None else None,
                "quality": self._quality.to_dict() if self._quality else None,
                "issues": issues,
                "reconnects": self._reconnects,
            }

    def _public_config(self) -> dict[str, Any] | None:
        if not self._config:
            return None
        d = self._config.to_dict()
        src = d.get("source") or ""
        if "@" in src and "://" in src:
            scheme, _, rest = src.partition("://")
            d["source"] = f"{scheme}://***@{rest.split('@', 1)[1]}"
        return d

    # ------------------------------------------------------------------ thread
    def _set_state(self, state: CameraState, message: str) -> None:
        with self._lock:
            # novas tentativas da mesma falha não se repetem no terminal
            retry = state == CameraState.CONNECTING and self._logged is not None
            if not retry and self._logged != (state, message):
                log.info("Câmera: %s - %s", state.value, message)
                self._logged = (state, message)
            self._state = state
            self._message = message
            if state == CameraState.CONNECTED:
                self._connected_since = time.monotonic()

    def _run(self) -> None:
        config = self._config
        assert config is not None
        first = True
        while not self._stop.is_set():
            if self._state != CameraState.WAITING:
                if not first:
                    with self._lock:
                        self._reconnects += 1
                self._set_state(CameraState.CONNECTING, "Conectando...")
            first = False
            try:
                source = self._factory(config)
                source.open()
            except SourceWaiting as e:
                self._source = None
                self._set_state(CameraState.WAITING, str(e))
                self._stop.wait(min(0.5, self.reconnect_delay))
                continue
            except (SourceError, ValueError, OSError) as e:
                self._source = None
                self._set_state(CameraState.ERROR, f"{e}. Nova tentativa em {self.reconnect_delay:g}s")
                self._stop.wait(self.reconnect_delay)
                continue
            except Exception as e:  # noqa: BLE001 - nunca derrubar a thread de captura
                log.exception("Erro inesperado ao abrir câmera")
                self._source = None
                self._set_state(CameraState.ERROR, f"Erro inesperado: {e}")
                self._stop.wait(self.reconnect_delay)
                continue

            self._source = source
            self._set_state(CameraState.CONNECTED, "Câmera conectada")
            try:
                ended = self._capture_loop(source)
            except Exception:  # noqa: BLE001 - a captura nunca pode morrer em silêncio
                log.exception("Erro no laço de captura; reconectando")
                ended = False
            try:
                source.close()
            except Exception:  # noqa: BLE001
                log.exception("Erro ao fechar câmera")
            if ended:
                self._set_state(CameraState.ENDED, "Fim do vídeo")
                return
            if not self._stop.is_set():
                self._set_state(
                    CameraState.SIGNAL_LOST,
                    f"Perda de sinal. Reconectando em {self.reconnect_delay:g}s...",
                )
                self._stop.wait(self.reconnect_delay)
        self._source = None

    def _capture_loop(self, source: VideoSource) -> bool:
        """Lê frames até parar, perder sinal (retorna False) ou acabar o arquivo (True)."""
        last_ok = time.monotonic()
        last_quality = 0.0
        fps_window: list[float] = []
        pace = None if source.is_live else (1.0 / (source.nominal_fps or 30))
        next_due = time.monotonic()
        media_t0 = next_due
        n_read = 0

        while not self._stop.is_set():
            try:
                img = source.read()
            except Exception:  # noqa: BLE001
                log.exception("Erro na leitura da câmera")
                img = None
            now = time.monotonic()
            if img is None:
                if source.finished:
                    return True
                if now - last_ok > self.signal_timeout:
                    return False
                self._stop.wait(0.01)
                continue
            last_ok = now
            fps_window.append(now)
            while fps_window and now - fps_window[0] > 2.0:
                fps_window.pop(0)
            span = fps_window[-1] - fps_window[0]
            # O relógio do Windows pode repetir o mesmo instante: evitar divisão por zero.
            fps = (len(fps_window) - 1) / span if len(fps_window) > 1 and span > 1e-6 else self._fps

            with self._lock:
                self._seq += 1
                frame = Frame(img, self._seq, now, media_t0 + n_read * pace if pace else source.capture_time)
                n_read += 1
                self._latest = frame
                self._fps = fps
                if self._state != CameraState.CONNECTED:
                    self._state = CameraState.CONNECTED
                    self._message = "Câmera conectada"

            if now - last_quality >= self.quality_interval:
                last_quality = now
                try:
                    q = assess_frame(img)
                    with self._lock:
                        self._quality = q
                except Exception:  # noqa: BLE001
                    log.exception("Falha ao avaliar qualidade")

            for fn in list(self._listeners):
                try:
                    fn(frame)
                except Exception:  # noqa: BLE001
                    log.exception("Erro em listener de frames")

            if pace:
                next_due += pace
                delay = next_due - time.monotonic()
                if delay > 0:
                    self._stop.wait(delay)
                else:
                    next_due = time.monotonic()
        return False

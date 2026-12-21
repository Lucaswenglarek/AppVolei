"""Celular como câmera, pelo navegador (página *Celular* do painel).

A página envia quadros JPEG por WebSocket com o instante da captura no relógio do
celular. O `PhoneHub` faz a ponte entre o WebSocket (asyncio) e a thread de captura.
O instante do celular é preservado: a variação da rede não entra no ajuste da trajetória.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque

import cv2
import numpy as np

from beach_referee.video.base import SourceError, VideoSource

MAX_QUEUE = 12  # ~0,4 s a 30 fps: acima disso descarta os mais antigos (menos atraso)


class PhoneHub:
    """Um celular por vez: o mais recente assume e o anterior é avisado."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._frames: deque[tuple[float, float, bytes]] = deque(maxlen=MAX_QUEUE)
        self._owner: object | None = None

    @property
    def connected(self) -> bool:
        return self._owner is not None

    def attach(self) -> object:
        token = object()
        with self._cond:
            self._owner = token
            self._frames.clear()
        return token

    def detach(self, token: object) -> None:
        with self._cond:
            if self._owner is token:
                self._owner = None
                self._frames.clear()

    def push(self, token: object, capture_ms: float, jpeg: bytes) -> bool:
        """False quando outro celular assumiu a câmera."""
        with self._cond:
            if self._owner is not token:
                return False
            self._frames.append((capture_ms / 1000.0, time.monotonic(), jpeg))
            self._cond.notify()
            return True

    def clear(self) -> None:
        with self._cond:
            self._frames.clear()

    def pop(self, timeout: float) -> tuple[object, float, float, bytes] | None:
        with self._cond:
            if not self._frames:
                self._cond.wait(timeout)
            if not self._frames:
                return None
            return (self._owner, *self._frames.popleft())


hub = PhoneHub()


class PhoneSource(VideoSource):
    is_live = True

    def __init__(self, label: str = "", phone_hub: PhoneHub = hub) -> None:
        self._label = label
        self._hub = phone_hub
        self._session: object | None = None
        self._offset = 0.0
        self._capture_time: float | None = None

    def open(self) -> None:
        if not self._hub.connected:
            raise SourceError("Esperando o celular: abra a página Celular nele e toque em Começar a filmar")
        self._hub.clear()

    def read(self) -> np.ndarray | None:
        item = self._hub.pop(0.2)
        if item is None:
            return None
        session, t_phone, t_arrival, jpeg = item
        if not math.isfinite(t_phone):
            return None
        if session is not self._session:  # celular novo ou página recarregada: outro relógio
            self._session = session
            start = t_arrival if self._capture_time is None else max(t_arrival, self._capture_time + 0.001)
            self._offset = start - t_phone
        t = t_phone + self._offset
        if abs(t - t_arrival) > 5.0:  # relógio do celular saltou (tela bloqueada, por exemplo)
            self._offset = t_arrival - t_phone
            t = t_arrival
        if self._capture_time is not None and t <= self._capture_time:
            return None
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        self._capture_time = t
        return img

    def close(self) -> None:
        self._session = None

    @property
    def capture_time(self) -> float | None:
        return self._capture_time

    @property
    def description(self) -> str:
        return self._label or "Celular (navegador)"

"""Fonte de vídeo baseada em OpenCV: webcam USB, câmera IP (HTTP/MJPEG),
câmera RTSP (segurança) e arquivos de vídeo."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import cv2
import numpy as np

from beach_referee.video.base import SourceError, VideoSource

NETWORK_TIMEOUT_MS = 5000

# O OpenCV só aceita opções do FFmpeg por esta variável de ambiente, que vale para o
# processo inteiro e é lida a cada abertura.
_FFMPEG_OPTIONS_ENV = "OPENCV_FFMPEG_CAPTURE_OPTIONS"
# TCP evita perda de pacotes (artefatos) em Wi-Fi; buffer mínimo reduz latência.
_RTSP_OPTIONS = "rtsp_transport;tcp|fflags;nobuffer"
_ffmpeg_env_lock = threading.Lock()


def open_video_file(path: str | Path) -> cv2.VideoCapture:
    """Abre um arquivo de vídeo sem herdar as opções de RTSP.

    Com "nobuffer" o FFmpeg descarta o primeiro quadro do arquivo, o que desloca em 1
    todas as anotações quadro a quadro. Use sempre esta função para ler arquivos: a trava
    impede a abertura enquanto uma conexão RTSP (até NETWORK_TIMEOUT_MS) usa as opções.
    """
    with _ffmpeg_env_lock:
        return cv2.VideoCapture(str(path))


def _open_rtsp(url: str, params: list[int]) -> cv2.VideoCapture:
    """Abre a câmera com as opções de RTSP e restaura o ambiente em seguida."""
    with _ffmpeg_env_lock:
        if _FFMPEG_OPTIONS_ENV in os.environ:  # definido pelo usuário: respeitar
            return cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
        os.environ[_FFMPEG_OPTIONS_ENV] = _RTSP_OPTIONS
        try:
            return cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
        finally:
            os.environ.pop(_FFMPEG_OPTIONS_ENV, None)


class OpenCVSource(VideoSource):
    def __init__(
        self,
        target: int | str,
        width: int | None = None,
        height: int | None = None,
        fps: float | None = None,
        is_file: bool = False,
        loop: bool = True,
        label: str = "",
    ) -> None:
        self.target = target
        self.width = width
        self.height = height
        self.fps = fps
        self.is_file = is_file
        self.loop = loop
        self.is_live = not is_file
        self._label = label
        self._cap: cv2.VideoCapture | None = None
        self._finished = False

    def open(self) -> None:
        target = self.target
        if self.is_file and not os.path.exists(str(target)):
            raise SourceError(f"Arquivo não encontrado: {target}")
        if self.is_file:
            cap = open_video_file(str(target))
        elif isinstance(target, int) and sys.platform.startswith("win"):
            cap = cv2.VideoCapture(target, cv2.CAP_DSHOW)
        elif isinstance(target, str):
            # Timeouts curtos: avisar rápido que a câmera de rede está inacessível.
            params = [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, NETWORK_TIMEOUT_MS,
                cv2.CAP_PROP_READ_TIMEOUT_MSEC, NETWORK_TIMEOUT_MS,
            ]
            if target.lower().startswith("rtsp"):
                cap = _open_rtsp(target, params)
            else:
                cap = cv2.VideoCapture(target, cv2.CAP_FFMPEG, params)
        else:
            cap = cv2.VideoCapture(target)

        if not cap.isOpened():
            cap.release()
            raise SourceError(f"Não foi possível abrir a câmera/fonte: {self.description}")

        if not self.is_file:
            if isinstance(target, int):
                # Muitas webcams só entregam 1080p a 30/60 fps em MJPG.
                cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            if self.width:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            if self.height:
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            if self.fps:
                cap.set(cv2.CAP_PROP_FPS, self.fps)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self._cap = cap
        self._finished = False

    def read(self) -> np.ndarray | None:
        if self._cap is None:
            return None
        ok, frame = self._cap.read()
        if not ok and self.is_file:
            if self.loop:
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self._cap.read()
            else:
                self._finished = True
        return frame if ok else None

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    @property
    def nominal_fps(self) -> float | None:
        if self._cap is None:
            return self.fps
        f = self._cap.get(cv2.CAP_PROP_FPS)
        return float(f) if f and f > 0 and f < 1000 else self.fps

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def description(self) -> str:
        if self._label:
            return self._label
        t = self.target
        if isinstance(t, str) and "@" in t:
            # Não exibir usuário/senha de câmeras IP em logs e na interface.
            scheme, _, rest = t.partition("://")
            t = f"{scheme}://***@{rest.split('@', 1)[1]}"
        return f"{'Arquivo' if self.is_file else 'Câmera'} {t}"

"""Contrato comum para qualquer fonte de vídeo.

Para suportar um novo modelo de câmera basta implementar `VideoSource` e
registrá-la em `beach_referee.video.factory.register_source`. O restante do
sistema (análise, interface, gravação) só enxerga frames BGR (numpy).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any

import numpy as np


class SourceKind(str, Enum):
    USB = "usb"  # webcam USB / placa de captura HDMI (índice 0, 1, ...)
    IP = "ip"  # câmera IP / celular com app de streaming (URL http/https/MJPEG)
    RTSP = "rtsp"  # câmera de segurança / IP com RTSP (rtsp://...)
    PHONE = "phone"  # celular pelo navegador (página Filmar do painel)
    FILE = "file"  # arquivo de vídeo gravado (análise posterior / testes)
    SYNTHETIC = "synthetic"  # cena simulada, para testar sem câmera (ex.: no Cloud)


class SourceError(RuntimeError):
    pass


class SourceWaiting(SourceError):
    """A fonte está certa, só não começou (ex.: nenhum celular filmando). Não é defeito."""


@dataclass
class CameraConfig:
    kind: SourceKind = SourceKind.SYNTHETIC
    source: str = ""  # índice (usb), URL (ip/rtsp) ou caminho (file)
    width: int | None = 1920
    height: int | None = 1080
    fps: float | None = 60
    loop: bool = True  # somente arquivos
    name: str = ""

    def __post_init__(self) -> None:
        self.kind = SourceKind(self.kind)
        if self.kind in (SourceKind.IP, SourceKind.RTSP, SourceKind.FILE) and not str(self.source).strip():
            raise ValueError("Informe a URL ou caminho da câmera")
        if self.kind == SourceKind.SYNTHETIC and str(self.source).strip():
            from beach_referee.video.synthetic import parse_stress  # evita import circular

            parse_stress(str(self.source))  # ValueError com as opções válidas
        if self.kind == SourceKind.RTSP and not str(self.source).lower().startswith(("rtsp://", "rtsps://")):
            raise ValueError("Endereço RTSP deve começar com rtsp://")
        if self.kind == SourceKind.USB:
            try:
                int(str(self.source or "0"))
            except ValueError as e:
                raise ValueError("Para câmera USB informe o índice (0, 1, 2...)") from e

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["kind"] = self.kind.value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CameraConfig:
        fields = {k: d.get(k) for k in ("kind", "source", "width", "height", "fps", "loop", "name") if k in d}
        if fields.get("source") is None:
            fields["source"] = ""
        fields["source"] = str(fields["source"])
        return cls(**fields)


class VideoSource(ABC):
    """Fonte de frames. Implementações não precisam ser thread-safe: o
    CameraManager garante que uma única thread as utiliza."""

    #: Fontes "ao vivo" entregam frames no ritmo da câmera. Fontes não ao vivo
    #: (arquivo, sintética) são cadenciadas pelo CameraManager usando nominal_fps.
    is_live: bool = True

    @abstractmethod
    def open(self) -> None:
        """Abre a fonte. Lança SourceError se não for possível."""

    @abstractmethod
    def read(self) -> np.ndarray | None:
        """Retorna o próximo frame BGR, ou None em caso de falha momentânea."""

    @abstractmethod
    def close(self) -> None: ...

    @property
    def nominal_fps(self) -> float | None:
        return None

    @property
    def capture_time(self) -> float | None:
        """Instante (escala do time.monotonic) em que o último quadro foi capturado, quando a
        própria câmera informa. None: vale o instante da chegada."""
        return None

    @property
    def finished(self) -> bool:
        """True quando a fonte terminou de forma definitiva (fim do arquivo)."""
        return False

    @property
    def description(self) -> str:
        return self.__class__.__name__

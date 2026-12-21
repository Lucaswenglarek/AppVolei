"""Registro de tipos de câmera.

Novos modelos (ex.: SDK proprietário de uma câmera, GStreamer, Jetson CSI)
podem ser adicionados com `register_source(kind, fabrica)` sem alterar o
restante da aplicação.
"""

from __future__ import annotations

from collections.abc import Callable

from beach_referee.video.base import CameraConfig, SourceKind, VideoSource
from beach_referee.video.opencv_source import OpenCVSource
from beach_referee.video.phone_source import PhoneSource
from beach_referee.video.synthetic import SyntheticSource

SourceFactory = Callable[[CameraConfig], VideoSource]

_REGISTRY: dict[str, SourceFactory] = {}


def register_source(kind: str, factory: SourceFactory) -> None:
    _REGISTRY[str(kind)] = factory


def create_source(config: CameraConfig) -> VideoSource:
    factory = _REGISTRY.get(config.kind.value)
    if factory is None:
        raise ValueError(f"Tipo de câmera não suportado: {config.kind}")
    return factory(config)


def available_kinds() -> list[str]:
    return list(_REGISTRY)


register_source(
    SourceKind.USB.value,
    lambda c: OpenCVSource(int(c.source or 0), c.width, c.height, c.fps, label=c.name),
)
register_source(
    SourceKind.IP.value,
    lambda c: OpenCVSource(c.source, c.width, c.height, c.fps, label=c.name),
)
register_source(
    SourceKind.RTSP.value,
    lambda c: OpenCVSource(c.source, c.width, c.height, c.fps, label=c.name),
)
register_source(SourceKind.PHONE.value, lambda c: PhoneSource(label=c.name))
register_source(
    SourceKind.FILE.value,
    lambda c: OpenCVSource(c.source, is_file=True, loop=c.loop, label=c.name),
)
register_source(
    SourceKind.SYNTHETIC.value,
    # na simulação, "source" pode trazer perturbações: "lighting,shake" ou "all" (Fase 5)
    lambda c: SyntheticSource(c.width or 1280, c.height or 720, c.fps or 30, stress=c.source or None),
)

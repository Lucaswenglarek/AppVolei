"""Módulo de recepção de vídeo (independente do tipo de câmera)."""

from beach_referee.video.base import CameraConfig, SourceError, SourceKind, VideoSource
from beach_referee.video.factory import available_kinds, create_source, register_source
from beach_referee.video.manager import CameraManager, CameraState, Frame

__all__ = [
    "CameraConfig",
    "CameraManager",
    "CameraState",
    "Frame",
    "SourceError",
    "SourceKind",
    "VideoSource",
    "available_kinds",
    "create_source",
    "register_source",
]

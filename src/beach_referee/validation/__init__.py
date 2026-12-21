"""Validação em vídeo (Fase 5): anotação humana como gabarito e relatório de precisão."""

from beach_referee.validation.annotations import EVENT_TYPES, AnnotationError, Annotations
from beach_referee.validation.report import analyze_video_for_report, compare, report_markdown

__all__ = [
    "EVENT_TYPES",
    "AnnotationError",
    "Annotations",
    "analyze_video_for_report",
    "compare",
    "report_markdown",
]

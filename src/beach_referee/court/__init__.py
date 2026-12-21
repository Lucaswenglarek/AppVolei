"""Módulo de identificação da quadra (calibração e posição na quadra)."""

from beach_referee.court.geometry import HomographyError, apply_homography, compute_homography
from beach_referee.court.model import (
    DEFAULT_CONTACT_RADIUS,
    STANDARD_LENGTH,
    STANDARD_WIDTH,
    CalibrationError,
    CourtCalibration,
    LineCall,
    PositionCall,
    classify_court_point,
    signed_distance_to_court,
)

__all__ = [
    "DEFAULT_CONTACT_RADIUS",
    "STANDARD_LENGTH",
    "STANDARD_WIDTH",
    "CalibrationError",
    "CourtCalibration",
    "HomographyError",
    "LineCall",
    "PositionCall",
    "apply_homography",
    "classify_court_point",
    "compute_homography",
    "signed_distance_to_court",
]

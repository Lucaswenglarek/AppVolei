"""Rotas de configuração da quadra (calibração por homografia)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from beach_referee.api.deps import core
from beach_referee.court import (
    DEFAULT_CONTACT_RADIUS,
    STANDARD_LENGTH,
    STANDARD_WIDTH,
    CalibrationError,
    CourtCalibration,
)
from beach_referee.court.geometry import HomographyError
from beach_referee.storage import safe_name

router = APIRouter(prefix="/api/court", tags=["court"])


class CalibrationIn(BaseModel):
    name: str = "Quadra principal"
    image_size: tuple[int, int]
    corners: list[tuple[float, float]] = Field(min_length=4, max_length=4)
    net: list[tuple[float, float]] | None = None
    length: float = STANDARD_LENGTH
    width: float = STANDARD_WIDTH


class TestPointIn(BaseModel):
    x: float
    y: float
    image_size: tuple[int, int] | None = None


def _build(body: CalibrationIn) -> CourtCalibration:
    try:
        return CourtCalibration(
            name=body.name.strip() or "Quadra principal",
            image_size=body.image_size,
            corners=body.corners,
            net=body.net or None,
            length=body.length,
            width=body.width,
        )
    except (CalibrationError, HomographyError, ValueError) as e:
        raise HTTPException(422, str(e)) from e


def _describe(cal: CourtCalibration) -> dict:
    cam = cal.camera()
    return {
        **cal.to_dict(),
        "overlay": cal.overlay_lines(grid_step=1.0),
        "reprojection_error": cal.reprojection_error(),
        # Fase 3: câmera estimada a partir da calibração (altura, distância, lente)
        "camera_model": cam.summary() if cam else None,
    }


@router.get("")
def get_court(request: Request):
    st = core(request)
    return {
        "active": _describe(st.court) if st.court else None,
        "saved": [{"name": c["name"], "created_at": c.get("created_at")} for c in st.courts.list()],
    }


@router.post("/preview")
def preview(body: CalibrationIn):
    return _describe(_build(body))


@router.post("")
def save(body: CalibrationIn, request: Request):
    st = core(request)
    cal = _build(body)
    try:
        safe_name(cal.name)
    except ValueError as e:
        raise HTTPException(422, "Nome de quadra inválido") from e
    st.courts.save(cal.to_dict())
    st.set_active_court(cal)
    return _describe(cal)


@router.post("/{name}/activate")
def activate(name: str, request: Request):
    st = core(request)
    data = st.courts.get(name)
    if not data:
        raise HTTPException(404, "Quadra não encontrada")
    cal = CourtCalibration.from_dict(data)
    st.set_active_court(cal)
    return _describe(cal)


@router.delete("/{name}")
def delete(name: str, request: Request):
    st = core(request)
    if not st.courts.delete(name):
        raise HTTPException(404, "Quadra não encontrada")
    if st.court and safe_name(st.court.name) == safe_name(name):
        st.set_active_court(None)
    return {"ok": True}


@router.post("/test-point")
def test_point(body: TestPointIn, request: Request):
    """Converte um clique na imagem em posição na quadra (ferramenta de verificação)."""
    st = core(request)
    if st.court is None:
        raise HTTPException(409, "Nenhuma quadra configurada")
    cal = st.court
    if body.image_size:
        cal = cal.scaled_to(*body.image_size)
    try:
        call = cal.classify_image_point((body.x, body.y), DEFAULT_CONTACT_RADIUS, uncertainty=0.10)
        mpp = cal.meters_per_pixel_at((body.x, body.y))
    except HomographyError as e:
        raise HTTPException(422, "Ponto fora da área mapeável (acima do horizonte)") from e
    return {**call.to_dict(), "meters_per_pixel": round(mpp, 4)}

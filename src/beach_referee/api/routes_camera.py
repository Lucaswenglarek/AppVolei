"""Rotas de câmera: conexão, status, snapshot e transmissão ao vivo (MJPEG)."""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from beach_referee.api.deps import access_scope, core
from beach_referee.api.state import AppState
from beach_referee.video import CameraConfig, available_kinds
from beach_referee.video.synthetic import SyntheticSource

router = APIRouter(prefix="/api/camera", tags=["camera"])

KIND_LABELS = {
    "usb": "Webcam USB / placa de captura",
    "ip": "Câmera IP / celular (HTTP, MJPEG)",
    "phone": "Celular pelo navegador (página Filmar)",
    "rtsp": "Câmera de segurança / IP (RTSP)",
    "file": "Arquivo de vídeo",
    "synthetic": "Simulação (sem câmera)",
}


class CameraConfigIn(BaseModel):
    kind: str
    source: str = ""
    width: int | None = 1920
    height: int | None = 1080
    fps: float | None = 60
    loop: bool = True
    name: str = ""
    save_as_default: bool = True


def apply_camera(st: AppState, cfg: CameraConfig, save: bool = True) -> None:
    st.match_recorder.stop()  # a gravação da partida não mistura câmeras
    st.camera.connect(cfg)
    st.pipeline.reset()  # cena nova: fundo e trajetórias recomeçam
    if save:
        st.update_settings({"camera": cfg.to_dict()})
    st.bump()


@router.get("/kinds")
def kinds():
    return [{"kind": k, "label": KIND_LABELS.get(k, k)} for k in available_kinds()]


@router.get("/status")
def status(request: Request):
    return core(request).camera.status()


@router.post("/connect")
def connect(body: CameraConfigIn, request: Request):
    st = core(request)
    try:
        cfg = CameraConfig.from_dict(body.model_dump(exclude={"save_as_default"}))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    apply_camera(st, cfg, body.save_as_default)
    return st.camera.status()


@router.post("/disconnect")
def disconnect(request: Request):
    st = core(request)
    st.camera.disconnect()
    st.bump()
    return st.camera.status()


@router.get("/snapshot.jpg")
def snapshot(request: Request, overlay: bool = False):
    st = core(request)
    f = st.camera.latest_frame()
    if f is None:
        raise HTTPException(503, "Sem imagem da câmera")
    jpg = st.render_frame(f.image, overlay, None, 92)
    h, w = f.image.shape[:2]
    return Response(
        jpg,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Frame-Width": str(w), "X-Frame-Height": str(h)},
    )


@router.get("/synthetic-corners")
def synthetic_corners(request: Request):
    """Cantos reais da quadra na simulação (para demonstrar a calibração)."""
    src = core(request).camera.source
    if not isinstance(src, SyntheticSource):
        raise HTTPException(404, "Disponível apenas com a câmera de simulação")
    return {"image_size": [src.width, src.height], "corners": src.ground_truth_corners}


@router.get("/stream.mjpg")
async def stream(request: Request, overlay: bool = True, max_frames: int | None = None):
    st = core(request)
    max_fps = float(st.settings.get("stream_max_fps", 25) or 25)
    quality = int(st.settings.get("stream_jpeg_quality", 80) or 80)
    max_width = int(st.settings.get("stream_max_width", 1280) or 1280)

    async def gen():
        last_seq = -1
        sent = 0
        last_placeholder = 0.0
        min_interval = 1.0 / max(1.0, max_fps)
        checked = time.monotonic()
        while True:
            if await request.is_disconnected():
                break
            if time.monotonic() - checked > 1.0:  # a sessão pode acabar com o vídeo aberto
                checked = time.monotonic()
                if access_scope(request) is None:
                    break
            f = st.camera.latest_frame()
            now = time.monotonic()
            if f is None or f.seq == last_seq:
                if f is None and now - last_placeholder > 1.0:
                    last_placeholder = now
                    msg = st.camera.status()["message"]
                    jpg = await asyncio.to_thread(st.placeholder_frame, msg)
                else:
                    await asyncio.sleep(0.01)
                    continue
            else:
                last_seq = f.seq
                jpg = await asyncio.to_thread(st.render_frame, f.image, overlay, max_width, quality)
            yield (
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                + str(len(jpg)).encode()
                + b"\r\n\r\n"
                + jpg
                + b"\r\n"
            )
            sent += 1
            if max_frames and sent >= max_frames:
                break
            await asyncio.sleep(min_interval)

    return StreamingResponse(
        gen(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store"},
    )

"""Celular como câmera (WebSocket com os quadros) e gravação da partida inteira."""

from __future__ import annotations

import asyncio
import struct
import time

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from beach_referee.api.auth import COOKIE
from beach_referee.api.deps import core
from beach_referee.api.routes_camera import apply_camera
from beach_referee.api.state import AppState
from beach_referee.video import CameraConfig, CameraState
from beach_referee.video.phone_source import hub

router = APIRouter(prefix="/api/phone", tags=["celular"])

HEADER = struct.Struct("<d")  # instante da captura (ms, relógio do celular) + JPEG
MAX_FRAME_BYTES = 4 * 1024 * 1024


def _use_phone(st: AppState) -> None:
    cfg = st.camera.config
    stopped = st.camera.status()["state"] == CameraState.DISCONNECTED.value
    if cfg is None or cfg.kind.value != "phone" or stopped:
        apply_camera(st, CameraConfig.from_dict({"kind": "phone", "name": "Celular"}))


@router.websocket("/ws")
async def phone_ws(websocket: WebSocket):
    """Recebe quadros e confirma cada um; o celular limita os pendentes e descarta o resto."""
    st: AppState = websocket.app.state.core
    if st.access(websocket.cookies.get(COOKIE)) is None:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    token = hub.attach()
    try:
        await asyncio.to_thread(_use_phone, st)
        await websocket.send_json({"ready": True})
        checked = time.monotonic()
        while True:
            data = await websocket.receive_bytes()
            if time.monotonic() - checked > 1.0:  # a sessão pode acabar durante a filmagem
                checked = time.monotonic()
                if st.access(websocket.cookies.get(COOKIE)) is None:
                    await websocket.close(code=4401)
                    return
            if not HEADER.size < len(data) <= MAX_FRAME_BYTES:
                await websocket.close(code=1009)
                return
            if not hub.push(token, HEADER.unpack_from(data)[0], data[HEADER.size:]):
                await websocket.close(code=4409)  # outro celular assumiu
                return
            await websocket.send_json({"ack": 1})
    except (WebSocketDisconnect, RuntimeError, KeyError):
        pass
    finally:
        hub.detach(token)


@router.get("/recording")
def recording_status(request: Request):
    return core(request).match_recorder.status()


@router.post("/recording/start")
def recording_start(request: Request):
    try:
        return core(request).match_recorder.start()
    except (RuntimeError, OSError) as e:
        raise HTTPException(409, str(e)) from e


@router.post("/recording/stop")
def recording_stop(request: Request):
    return core(request).match_recorder.stop()

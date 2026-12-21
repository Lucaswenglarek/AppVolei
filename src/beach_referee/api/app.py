"""Criação da aplicação FastAPI (API + interface web)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.types import Scope

from beach_referee import __version__
from beach_referee.api import (
    routes_auth,
    routes_camera,
    routes_court,
    routes_match,
    routes_phone,
    routes_replay,
    routes_users,
    routes_validation,
    routes_vision,
)
from beach_referee.api.auth import PUBLIC_PATHS, allows
from beach_referee.api.deps import core, get_access
from beach_referee.api.state import AppState
from beach_referee.video import CameraConfig, VideoSource, create_source

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

DOCS_PATHS = ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")
MAX_LOGIN_BYTES = 4096
MAX_USER_BYTES = 65536
RECORDING_MODES = ("none", "record_full", "record_then_analyze")


def small_body(request: Request, limit: int) -> bool:
    """Recusa corpo grande ou de tamanho não informado antes de lê-lo."""
    if "transfer-encoding" in request.headers:
        return False
    size = request.headers.get("content-length", "0")
    return size.isdecimal() and int(size) <= limit


class RevalidatingStaticFiles(StaticFiles):
    """Interface sempre atualizada: o navegador revalida (ETag) a cada carga,
    evitando módulos JS antigos em cache após atualizar o sistema."""

    async def get_response(self, path: str, scope: Scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


class SettingsPatch(BaseModel):
    recording_mode: str | None = None
    review_threshold: float | None = None
    stream_max_fps: int | None = None
    stream_jpeg_quality: int | None = None
    replay_enabled: bool | None = None
    default_rules: dict[str, Any] | None = None


def create_app(
    data_dir: Path | str = "data",
    source_factory: Callable[[CameraConfig], VideoSource] = create_source,
    autoconnect_camera: bool = True,
) -> FastAPI:
    state = AppState(Path(data_dir), source_factory)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if autoconnect_camera:
            try:
                state.camera.connect(CameraConfig.from_dict(state.settings["camera"]))
            except (ValueError, KeyError, TypeError):
                log.warning("Configuração de câmera salva é inválida; conecte pela interface")
        if state.settings.get("analysis_enabled", True):
            state.pipeline.start()
        state.replays.start()
        yield
        state.replays.stop()
        state.clips.stop()
        state.match_recorder.stop()
        state.pipeline.stop()
        state.camera.disconnect()

    app = FastAPI(title="Beach Referee AI", version=__version__, lifespan=lifespan)
    app.state.core = state

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        """Com senha definida, toda a API (inclusive vídeo e imagens) exige a sessão."""
        path = request.url.path
        if path.startswith("/api/") and path not in PUBLIC_PATHS:
            who = get_access(request)
            if who is None:
                return JSONResponse({"detail": "Entre para continuar", "auth": True}, status_code=401)
            if not allows(who.role, who.in_match, who.owner, request.method, path):
                return JSONResponse({"detail": "Seu acesso não permite isto"}, status_code=403)
            if who.role != "full" and not small_body(request, MAX_USER_BYTES):
                return JSONResponse({"detail": "Pedido grande demais"}, status_code=413)
        elif path in DOCS_PATHS and getattr(get_access(request), "role", None) != "full":
            return JSONResponse({"detail": "Entre com a senha do painel"}, status_code=401)
        elif path in PUBLIC_PATHS and not small_body(request, MAX_LOGIN_BYTES):
            return JSONResponse({"detail": "Pedido grande demais"}, status_code=413)
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        return resp

    app.include_router(routes_auth.router)
    app.include_router(routes_users.router)
    app.include_router(routes_camera.router)
    app.include_router(routes_phone.router)
    app.include_router(routes_court.router)
    app.include_router(routes_match.router)
    app.include_router(routes_vision.router)
    app.include_router(routes_validation.router)
    app.include_router(routes_replay.router)

    @app.get("/api/health")
    def health(request: Request):
        host = getattr(core(request), "listen_host", None)
        return {"ok": True, "version": __version__,
                "local_only": host in ("127.0.0.1", "localhost", "::1") if host else None}

    @app.get("/api/settings")
    def get_settings(request: Request):
        return core(request).settings

    @app.put("/api/settings")
    def put_settings(body: SettingsPatch, request: Request):
        from fastapi import HTTPException

        patch = body.model_dump(exclude_none=True)
        if "recording_mode" in patch and patch["recording_mode"] not in RECORDING_MODES:
            raise HTTPException(422, "Modo de gravação inválido")
        if "review_threshold" in patch and not 0 <= patch["review_threshold"] <= 1:
            raise HTTPException(422, "Limiar de revisão deve estar entre 0 e 1")
        st = core(request)
        settings = st.update_settings(patch)
        if "replay_enabled" in patch:
            st.replays.enabled = bool(patch["replay_enabled"])
            if not st.replays.enabled:
                st.replays.clear_buffer()
        if "review_threshold" in patch and st.match is not None:
            st.match.review_threshold = patch["review_threshold"]
            st.save_match()
        return settings

    @app.websocket("/api/ws")
    async def ws(websocket: WebSocket):
        """Envia placar e status da câmera em tempo real para a interface."""
        st: AppState = websocket.app.state.core
        who = get_access(websocket)
        if who is None:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        last_version = -1
        checked = 0.0
        last_camera = 0.0
        last_vision = 0.0
        loop = asyncio.get_running_loop()
        try:
            while True:
                now = loop.time()
                if now - checked >= 1.0 or st.version != last_version:
                    checked = now
                    before, who = who, get_access(websocket)
                    if who is None:  # senha trocada, conta bloqueada ou partida encerrada
                        await websocket.close(code=4401)
                        return
                    if who.in_match != before.in_match:
                        last_version = -1
                if st.version != last_version:
                    last_version = st.version
                    with st.lock:
                        match = st.match.state() if st.match and who.in_match else None
                    await websocket.send_json({"type": "match", "match": match, "version": last_version})
                if who.in_match and now - last_camera >= 1.0:
                    last_camera = now
                    await websocket.send_json({"type": "camera", "camera": st.camera.status()})
                if who.in_match and now - last_vision >= 0.4:
                    last_vision = now
                    await websocket.send_json({"type": "vision", "vision": routes_vision.vision_status(st)})
                await asyncio.sleep(0.1)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            with contextlib.suppress(Exception):
                await websocket.close()

    # Interface web (arquivos estáticos, sem etapa de build)
    if WEB_DIR.exists():
        app.mount("/static", RevalidatingStaticFiles(directory=WEB_DIR), name="static")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    return app

"""Rotas da Fase 2: análise (detecção + rastreamento), trajetórias e clipes."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from beach_referee.api.deps import core, get_access
from beach_referee.video import CameraConfig, SourceKind
from beach_referee.vision.trajectories import TrajectoryRecorder

router = APIRouter(prefix="/api", tags=["vision"])


class EnableIn(BaseModel):
    enabled: bool


class VisionConfigIn(BaseModel):
    detector: str | None = None
    onnx_model_path: str | None = None
    onnx_class_id: int | None = None
    onnx_confidence: float | None = Field(default=None, ge=0.01, le=0.99)
    show_candidates: bool | None = None


class ClipStartIn(BaseModel):
    label: str = ""
    max_seconds: float = Field(default=120, ge=1, le=3600)


def vision_status(request_or_state) -> dict:
    st = request_or_state if hasattr(request_or_state, "pipeline") else core(request_or_state)
    return {
        **st.pipeline.status(),
        "warning": st.detector_warning,
        "settings": {
            k: st.settings.get(k)
            for k in ("detector", "onnx_model_path", "onnx_class_id", "onnx_confidence", "show_candidates")
        },
        "clip": st.clips.status(),
        "contacts": {**st.contacts.stats(), "version": st.contacts.version},
        "referee": referee_status(st),
    }


def referee_status(st) -> dict:
    return {
        **st.pipeline.referee_status(),
        "mode": st.settings.get("referee_mode", "assist"),
        "last": st.decisions[-1] if st.decisions else None,
        "decisions": len(st.decisions),
    }


# -------------------------------------------------------------- arbitragem
class RefereeConfigIn(BaseModel):
    mode: str


@router.get("/referee")
def get_referee(request: Request, limit: int = 30):
    st = core(request)
    return {**referee_status(st), "history": list(st.decisions)[::-1][:limit]}


@router.put("/referee/config")
def referee_config(body: RefereeConfigIn, request: Request):
    st = core(request)
    if body.mode not in ("off", "assist", "auto"):
        raise HTTPException(422, "Modo deve ser 'off', 'assist' ou 'auto'")
    st.update_settings({"referee_mode": body.mode})
    return referee_status(st)


@router.post("/referee/rally")
def referee_start_rally(request: Request):
    st = core(request)
    if not st.pipeline.enabled or not st.pipeline.start_rally():
        raise HTTPException(409, "A análise de vídeo precisa estar ligada e recebendo quadros")
    st.bump()
    return referee_status(st)


@router.post("/referee/rally/end")
def referee_end_rally(request: Request):
    st = core(request)
    st.pipeline.end_rally("Rali encerrado pelo operador")
    st.bump()
    return referee_status(st)


@router.get("/vision/status")
def status(request: Request):
    return vision_status(request)


@router.post("/vision/enable")
def enable(body: EnableIn, request: Request):
    st = core(request)
    st.set_analysis_enabled(body.enabled)
    return vision_status(st)


@router.put("/vision/config")
def config(body: VisionConfigIn, request: Request):
    st = core(request)
    patch = body.model_dump(exclude_none=True)
    if "detector" in patch and patch["detector"] not in ("classic", "onnx"):
        raise HTTPException(422, "Detector deve ser 'classic' ou 'onnx'")
    st.update_settings(patch)
    if any(k != "show_candidates" for k in patch):
        st.rebuild_pipeline()
    return vision_status(st)


@router.post("/vision/reset")
def reset(request: Request):
    core(request).pipeline.reset()
    return {"ok": True}


# ------------------------------------------------------------- trajetórias
@router.get("/vision/trajectories")
def list_trajectories(request: Request, limit: int = 100):
    return core(request).trajectories.list(limit)


@router.get("/vision/trajectories/{rec_id}")
def get_trajectory(rec_id: str, request: Request):
    rec = core(request).trajectories.get(rec_id)
    if rec is None:
        raise HTTPException(404, "Trajetória não encontrada")
    return rec


@router.get("/vision/trajectories/{rec_id}/csv")
def trajectory_csv(rec_id: str, request: Request):
    rec = core(request).trajectories.get(rec_id)
    if rec is None:
        raise HTTPException(404, "Trajetória não encontrada")
    return Response(
        ("\ufeff" + TrajectoryRecorder.to_csv(rec)).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="trajetoria-{rec_id}.csv"'},
    )


@router.delete("/vision/trajectories")
def clear_trajectories(request: Request):
    return {"deleted": core(request).trajectories.delete_all()}


# ---------------------------------------------------------------- contatos
class VerdictIn(BaseModel):
    verdict: str | None  # "in" | "out" | "no_contact" | None (desfaz)


@router.get("/vision/contacts")
def list_contacts(request: Request, limit: int = 100):
    st = core(request)
    return {"stats": st.contacts.stats(), "contacts": st.contacts.list(limit)}


@router.get("/vision/contacts/{contact_id}")
def get_contact(contact_id: str, request: Request):
    item = core(request).contacts.get(contact_id)
    if item is None:
        raise HTTPException(404, "Contato não encontrado")
    return item


@router.get("/vision/contacts/{contact_id}/snapshot")
def contact_snapshot(contact_id: str, request: Request):
    st, who = core(request), get_access(request)
    if who is None or who.role != "full":  # convidados: só os lances da partida em andamento
        with st.lock:
            items = [*st.match.events, *st.match.pending] if st.match else []
            allowed = any((e.evidence or {}).get("contact_id") == contact_id for e in items)
        if not allowed:
            raise HTTPException(404, "Imagem do contato não encontrada")
    p = core(request).contacts.snapshot_path(contact_id)
    if p is None:
        raise HTTPException(404, "Imagem do contato não encontrada")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.put("/vision/contacts/{contact_id}/verdict")
def contact_verdict(contact_id: str, body: VerdictIn, request: Request):
    st = core(request)
    try:
        item = st.contacts.set_verdict(contact_id, body.verdict)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if item is None:
        raise HTTPException(404, "Contato não encontrado")
    st.bump()
    return item


@router.delete("/vision/contacts")
def clear_contacts(request: Request):
    st = core(request)
    n = st.contacts.clear()
    st.bump()
    return {"deleted": n}


# ------------------------------------------------------------------ clipes
@router.get("/clips")
def list_clips(request: Request):
    st = core(request)
    return {"recording": st.clips.status(), "clips": st.clips.list()}


@router.post("/clips/start")
def start_clip(body: ClipStartIn, request: Request):
    st = core(request)
    cam = st.camera.status()
    if cam["state"] != "connected":
        raise HTTPException(409, "Conecte a câmera antes de gravar")
    fps = cam["fps"] or (st.camera.config.fps if st.camera.config else 30) or 30
    try:
        st.clips.start(fps=round(float(fps)), label=body.label, max_seconds=body.max_seconds)
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, "Nome do clipe inválido") from e
    return st.clips.status()


@router.post("/clips/stop")
def stop_clip(request: Request):
    st = core(request)
    info = st.clips.stop()
    if info is None:
        raise HTTPException(409, "Nenhuma gravação em andamento")
    return info


@router.get("/clips/{name}/video")
def download_clip(name: str, request: Request):
    try:
        p = core(request).clips.path_of(name)
    except ValueError:
        p = None
    if p is None:
        raise HTTPException(404, "Clipe não encontrado")
    return FileResponse(p, media_type="video/x-msvideo", filename=p.name)


@router.delete("/clips/{name}")
def delete_clip(name: str, request: Request):
    st = core(request)
    try:
        p = st.clips.path_of(name)
        cfg = st.camera.config
        in_use = st.camera.status()["state"] not in ("disconnected", "error", "waiting")
        if in_use and p is not None and cfg is not None and cfg.kind == SourceKind.FILE and Path(cfg.source) == p:
            raise HTTPException(409, 'Clipe em uso pela câmera. Conecte outra câmera antes de excluir.')
        ok = st.clips.delete(name)
    except ValueError:
        ok = False
    except PermissionError as e:
        raise HTTPException(409, 'Arquivo em uso; tente novamente em instantes.') from e
    if not ok:
        raise HTTPException(404, "Clipe não encontrado")
    return {"ok": True}


@router.post("/clips/{name}/analyze")
def analyze_clip(name: str, request: Request):
    """Reproduz o clipe como se fosse a câmera, com a análise ligada."""
    st = core(request)
    try:
        p = st.clips.path_of(name)
    except ValueError:
        p = None
    if p is None:
        raise HTTPException(404, "Clipe não encontrado")
    st.camera.connect(CameraConfig(kind=SourceKind.FILE, source=str(p), loop=False, name=f"Clipe {name}"))
    st.pipeline.reset()
    if not st.pipeline.enabled:
        st.set_analysis_enabled(True)
    st.bump()
    return st.camera.status()

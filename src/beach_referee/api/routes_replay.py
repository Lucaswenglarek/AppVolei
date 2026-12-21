"""API do replay do lance (Fase 6)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from beach_referee.api.deps import can_see_match, core, is_mine

router = APIRouter(prefix="/api/replays", tags=["replay"])


def _check(request: Request, rid: str) -> str:
    """Só quem está na partida do replay, ou quem a criou."""
    st = core(request)
    meta = st.replays.get(rid) if rid.startswith("replay") and len(rid) <= 120 else None
    match_id = ((meta or {}).get("meta") or {}).get("match_id")
    live = match_id is not None and match_id == st.match_id and can_see_match(request)
    if meta is None or not (live or is_mine(request, st.owner_of(match_id))):
        raise HTTPException(404, "Replay não encontrado")
    return rid


@router.get("")
def list_replays(request: Request, limit: int = 50):
    st = core(request)
    items = [r for r in st.replays.list(max(1, min(limit, 300)))
             if is_mine(request, st.owner_of((r.get("meta") or {}).get("match_id")))]
    return {"status": st.replays.status(), "replays": items}


class ReplayIn(BaseModel):
    label: str = ""


@router.post("")
def request_replay(body: ReplayIn, request: Request):
    """Operador pede o replay de agora (lance que o sistema não decidiu)."""
    st = core(request)
    if not st.replays.enabled:
        raise HTTPException(409, "Replay desligado nas configurações")
    if st.replays.status()["buffered_s"] <= 0:
        raise HTTPException(409, "Sem vídeo no buffer (câmera conectada?)")
    # o centro fica um pouco antes de agora: o lance já aconteceu quando o operador pede
    rid = st.replays.request(None, label=body.label or "Pedido do operador", meta={"match_id": st.match_id})
    p = st.replays._pending.get(rid)  # noqa: SLF001 - ajuste do centro do pedido manual
    if p is not None:
        p["center_seq"] -= int(st.replays.after_s * (st.replays.fps or 30))
    return {"id": rid}


@router.get("/{rid}")
def get_replay(rid: str, request: Request):
    meta = core(request).replays.get(_check(request, rid))
    if meta is None:
        raise HTTPException(404, "Replay não encontrado")
    return meta


@router.get("/{rid}/frame/{i}")
def replay_frame(rid: str, i: int, request: Request):
    jpg = core(request).replays.frame(_check(request, rid), i)
    if jpg is None:
        raise HTTPException(404, "Quadro não encontrado")
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/{rid}/video")
def replay_video(rid: str, request: Request):
    p = core(request).replays.video(_check(request, rid))
    if p is None:
        raise HTTPException(404, "Replay não encontrado ou ainda sendo gravado")
    return FileResponse(p, media_type="video/x-msvideo", filename=p.name)

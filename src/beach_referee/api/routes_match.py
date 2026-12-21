"""Rotas de partida, placar e histórico."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from beach_referee.api.auth import SAME_PASSWORD, AuthError
from beach_referee.api.deps import Access, core, get_access, is_mine
from beach_referee.scoring import PRESETS, Match, MatchError, MatchRules

router = APIRouter(prefix="/api", tags=["match"])
IDLE_MATCH = timedelta(minutes=30)


class NewMatchIn(BaseModel):
    team_a: str = Field(default="Equipe A", max_length=40)
    team_b: str = Field(default="Equipe B", max_length=40)
    preset: str | None = "oficial"
    rules: dict[str, Any] | None = None
    first_server: Literal["A", "B"] = "A"
    team_a_side: Literal["left", "right"] = "left"
    video: bool = True  # False: só placar, marcado à mão
    password: str = ""  # senha da partida (opcional): outros celulares entram só nela


class PointIn(BaseModel):
    team: Literal["A", "B"] | None = None
    side: Literal["left", "right"] | None = None


class CorrectIn(BaseModel):
    team: Literal["A", "B"] | None = None  # None = anular
    note: str = ""


def _current(request: Request) -> Match:
    m = core(request).match
    if m is None:
        raise HTTPException(404, "Nenhuma partida em andamento")
    return m


def _mutate(request: Request, fn):
    st = core(request)
    with st.lock:
        m = _current(request)
        try:
            fn(m)
        except MatchError as e:
            raise HTTPException(409, str(e)) from e
        st.save_match()
        return m.state()


def _busy(current: Match | None, who: Access) -> bool:
    """Uma conta não derruba a partida de outra pessoa, a não ser que esteja parada há tempo."""
    if who.role == "full" or current is None or current.status == "finished" or who.owner:
        return False
    try:
        last = datetime.fromisoformat(current.updated_at)
    except (TypeError, ValueError):
        return False
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - last < IDLE_MATCH


@router.get("/presets")
def presets():
    return {k: v for k, v in PRESETS.items()}


@router.get("/match")
def get_match(request: Request):
    m, who = core(request).match, get_access(request)
    return m.state() if m and who and who.in_match else None


@router.post("/match")
def new_match(body: NewMatchIn, request: Request):
    st = core(request)
    who = get_access(request)
    if who is None:
        raise HTTPException(401, "Entre para continuar")
    try:
        if body.rules and who.role == "full":
            rules = MatchRules.from_dict(body.rules)
        elif body.preset and body.preset in PRESETS:
            rules = MatchRules.from_dict(PRESETS[body.preset]["rules"])
        else:
            rules = MatchRules.from_dict(st.settings.get("default_rules"))
    except (TypeError, ValueError) as e:
        raise HTTPException(422, f"Regras inválidas: {e}") from e
    with st.lock:
        if _busy(st.match, who):
            raise HTTPException(409, "Já há uma partida de outra pessoa em andamento. Espere terminar "
                                     "ou peça o ID e a senha para entrar nela")
        match = Match(
            team_a=body.team_a,
            team_b=body.team_b,
            rules=rules,
            first_server=body.first_server,
            team_a_side=body.team_a_side,
            review_threshold=float(st.settings.get("review_threshold", 0.85)),
            court=st.court.name if st.court else None,
        )
        if who.role == "full" and body.password and st.auth.verify(body.password):
            raise HTTPException(422, SAME_PASSWORD)
        match.video = body.video
        match.owner = who.user["id"] if who.user else None
        if body.password:  # antes de trocar: senha inválida não encerra a partida atual
            try:
                st.auth.set_match_password(match.id, body.password)
            except AuthError as e:
                raise HTTPException(422, str(e)) from e
        if st.match is not None:
            st.matches.save(st.match.to_dict())
        st.match = match
        st.save_match()
    st.match_changed()
    return match.state()


class VideoIn(BaseModel):
    on: bool


@router.post("/match/video")
def set_video(body: VideoIn, request: Request):
    """Passa a partida em andamento de "só placar" para com vídeo, ou o contrário."""
    state = _mutate(request, lambda m: setattr(m, "video", body.on) or m._touch())
    if not body.on:
        core(request).match_recorder.stop()
    return state


@router.post("/match/point")
def point(body: PointIn, request: Request):
    def fn(m: Match):
        team = body.team
        if team is None:
            if body.side is None:
                raise MatchError("Informe a equipe ou o lado")
            sides = m.state()["sides"]
            team = "A" if sides["A"] == body.side else "B"
        m.award_point(team, source="manual", reason="Ponto marcado pelo operador")

    state = _mutate(request, fn)
    core(request).pipeline.end_rally("Rali encerrado: ponto marcado pelo operador")
    return state


@router.post("/match/undo")
def undo(request: Request):
    return _mutate(request, lambda m: m.undo_last())


@router.post("/match/points/{point_id}/correct")
def correct(point_id: str, body: CorrectIn, request: Request):
    return _mutate(request, lambda m: m.correct_point(point_id, body.team, body.note))


@router.post("/match/reviews/{review_id}/resolve")
def resolve(review_id: str, body: CorrectIn, request: Request):
    return _mutate(request, lambda m: m.resolve_review(review_id, body.team))


@router.post("/match/reviews/discard-all")
def discard_all(request: Request):
    return _mutate(request, lambda m: m.discard_reviews())


@router.post("/match/swap-sides")
def swap_sides(request: Request):
    return _mutate(request, lambda m: m.swap_sides())


@router.post("/match/pause")
def pause(request: Request):
    return _mutate(request, lambda m: m.pause())


@router.post("/match/resume")
def resume(request: Request):
    return _mutate(request, lambda m: m.resume())


@router.post("/match/end")
def end(request: Request):
    return _mutate(request, lambda m: m.end())


@router.post("/match/reset")
def reset(request: Request):
    """Reinicia a partida atual (zera pontos, mantém equipes e regras)."""

    def fn(m: Match):
        m.events.clear()
        m.pending.clear()
        m.paused = False
        m.ended_manually = False
        m.ended_at = None
        m.side_flip = False
        m._seen_event_ids.clear()
        m._touch()

    return _mutate(request, fn)


@router.post("/match/close")
def close(request: Request):
    """Sai da partida atual (ela continua salva no histórico)."""
    st = core(request)
    with st.lock:
        if st.match is not None:
            st.matches.save(st.match.to_dict())
        st.match = None
        st.bump()
    st.match_changed()
    return {"ok": True}


# ----------------------------------------------------------------- histórico
@router.get("/matches")
def list_matches(request: Request):
    out = []
    videos = core(request).match_recorder.count_by_match()
    for d in core(request).matches.list():
        if not is_mine(request, d.get("owner")):
            continue
        out.append(
            {
                "id": d["id"],
                "team_a": d["team_a"],
                "team_b": d["team_b"],
                "created_at": d.get("created_at"),
                "ended_at": d.get("ended_at"),
                "court": d.get("court"),
                "video": d.get("video", True),
                "videos": videos.get(d["id"], 0),
                **d.get("summary", {}),
            }
        )
    return out


def _load(request: Request, match_id: str) -> Match:
    m = _find(request, match_id)
    if not is_mine(request, m.owner):
        raise HTTPException(404, "Partida não encontrada")
    return m


def _find(request: Request, match_id: str) -> Match:
    st = core(request)
    if st.match is not None and st.match.id == match_id:
        return st.match
    try:
        data = st.matches.get(match_id)
    except ValueError:
        data = None
    if not data:
        raise HTTPException(404, "Partida não encontrada")
    return Match.from_dict(data)


@router.get("/matches/{match_id}")
def get_saved(match_id: str, request: Request):
    return _load(request, match_id).state()


@router.post("/matches/{match_id}/open")
def open_saved(match_id: str, request: Request):
    st = core(request)
    m = _load(request, match_id)
    with st.lock:
        if st.match is not None and st.match.id != m.id:
            st.matches.save(st.match.to_dict())
        st.match = m
        st.save_match()
    st.match_changed()
    return m.state()


@router.delete("/matches/{match_id}")
def delete_saved(match_id: str, request: Request):
    m = _load(request, match_id)
    try:
        ok = core(request).delete_match(m.id)
    except OSError as e:  # no Windows, arquivo aberto não pode ser apagado
        raise HTTPException(409, "O vídeo está em uso. Feche-o e tente de novo") from e
    if not ok:
        raise HTTPException(404, "Partida não encontrada")
    return {"ok": True}


@router.get("/matches/{match_id}/videos")
def match_videos(match_id: str, request: Request):
    return core(request).match_recorder.videos_of(_load(request, match_id).id)


def _video(request: Request, match_id: str, name: str):
    p = core(request).match_recorder.video_path(_load(request, match_id).id, name)
    if p is None:
        raise HTTPException(404, "Vídeo não encontrado")
    return p


@router.get("/matches/{match_id}/videos/{name}")
def match_video(match_id: str, name: str, request: Request, download: bool = False):
    return FileResponse(_video(request, match_id, name), media_type="video/mp4", filename=name,
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Cache-Control": "private, no-store"})


@router.delete("/matches/{match_id}/videos/{name}")
def delete_video(match_id: str, name: str, request: Request):
    try:
        _video(request, match_id, name).unlink()
    except OSError as e:
        raise HTTPException(409, "O vídeo está em uso. Feche-o e tente de novo") from e
    return match_videos(match_id, request)


@router.get("/matches/{match_id}/report.csv")
def report_csv(match_id: str, request: Request):
    s = _load(request, match_id).state()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Partida", s["id"]])
    w.writerow(["Equipe A", s["team_a"]])
    w.writerow(["Equipe B", s["team_b"]])
    w.writerow(["Sets", " | ".join(f"{x['a']}-{x['b']}" for x in s["sets"])])
    winner = {"A": s["team_a"], "B": s["team_b"]}.get(s["winner"] or "", "-")
    w.writerow(["Vencedor", winner])
    w.writerow([])
    w.writerow(["#", "Horário (UTC)", "Set", "Equipe", "Placar após", "Origem", "Confiança", "Válido", "Motivo", "Observação"])
    for i, p in enumerate(s["points"], 1):
        team_name = s["team_a"] if p["team"] == "A" else s["team_b"]
        score = f"{p['score_after'][0]}-{p['score_after'][1]}" if p.get("score_after") else ""
        w.writerow([
            i,
            p["created_at"],
            p.get("set") or "",
            team_name,
            score,
            p["source"],
            "" if p.get("confidence") is None else f"{p['confidence']:.2f}",
            "sim" if p["applied"] else "não",
            p.get("reason", ""),
            p.get("note", ""),
        ])
    data = "\ufeff" + buf.getvalue()  # BOM para o Excel reconhecer UTF-8
    return Response(
        data.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="partida-{s["id"]}.csv"'},
    )

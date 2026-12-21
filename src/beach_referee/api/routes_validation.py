"""API da validação (Fase 5): vídeos, quadros exatos, anotação e relatório de precisão."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel

from beach_referee.api.deps import core, is_mine
from beach_referee.court import CourtCalibration
from beach_referee.recording.match_recorder import match_of
from beach_referee.storage import read_json
from beach_referee.validation.annotations import AnnotationError


def _own_video(request: Request) -> None:
    """Vídeo de partida é só de quem a criou, também aqui."""
    if not _visible(request, request.path_params.get("name", "")):
        raise HTTPException(404, "Vídeo não encontrado")


def _visible(request: Request, name: str) -> bool:
    return is_mine(request, core(request).owner_of(match_of(name)))


router = APIRouter(prefix="/api/validation", tags=["validação"], dependencies=[Depends(_own_video)])
MAX_UPLOAD = 4 * 1024**3  # 4 GB


def _lib(request: Request):
    return core(request).videos


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except FileNotFoundError as e:
        raise HTTPException(404, "Vídeo não encontrado") from e
    except AnnotationError as e:
        raise HTTPException(422, str(e)) from e
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@router.get("/videos")
def list_videos(request: Request):
    return {"videos": [v for v in _lib(request).list() if _visible(request, v["name"])], "folder": str(_lib(request).videos.resolve())}


@router.get("/videos/{source}/{name}")
def video_info(source: str, name: str, request: Request):
    return _guard(_lib(request).info, source, name)


@router.get("/videos/{source}/{name}/frame/{n}")
def video_frame(source: str, name: str, n: int, request: Request, w: int | None = None):
    jpg = _guard(_lib(request).frame_jpeg, source, name, n, w)
    if jpg is None:
        raise HTTPException(404, "Quadro fora do vídeo")
    return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "max-age=600"})


@router.put("/videos/upload")
async def upload_video(request: Request, filename: str):
    """Recebe o arquivo como corpo bruto (sem formulário), em partes, direto para o disco."""
    lib = _lib(request)
    target = _guard(lib.save_upload_target, filename)
    tmp = target.with_suffix(target.suffix + ".part")
    size = 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "Vídeo maior que 4 GB")
                f.write(chunk)
        if size == 0:
            raise HTTPException(422, "Arquivo vazio")
        tmp.replace(target)
    finally:
        if tmp.exists():
            tmp.unlink()
    try:
        info = lib.info("videos", target.name)
    except Exception:
        info = None
    if not info or not info["frames"]:
        target.unlink(missing_ok=True)
        raise HTTPException(422, "O OpenCV não conseguiu ler esse vídeo (tente MP4/H.264 ou AVI)")
    return info


@router.get("/videos/{source}/{name}/court")
def video_court(source: str, name: str, request: Request, court: str | None = None):
    """Linhas da quadra no tamanho do vídeo (guia visual da anotação) + linha da rede (divide os lados)."""
    st = core(request)
    info = _guard(st.videos.info, source, name)
    cal = st.court
    if court:
        data = st.courts.get(court)
        cal = CourtCalibration.from_dict(data) if data else None
    if cal is None or not info["width"]:
        return {"court": None}
    cal = cal.scaled_to(info["width"], info["height"])
    net = [cal.court_to_image((cal.length / 2, 0.0)), cal.court_to_image((cal.length / 2, cal.width))]
    return {"court": cal.name, "overlay": cal.overlay_lines(),
            "net_line": [[round(u, 1), round(v, 1)] for u, v in net]}


@router.delete("/videos/{source}/{name}")
def delete_video(source: str, name: str, request: Request):
    _guard(_lib(request).delete, source, name)
    return {"ok": True}


class SyntheticIn(BaseModel):
    stress: str = ""
    seconds: float | None = None
    width: int = 1280
    height: int = 720


@router.post("/videos/synthetic")
def make_synthetic(body: SyntheticIn, request: Request):
    """Grava um vídeo da simulação com gabarito exato (para conhecer a tela e o relatório)."""
    from beach_referee.tools.export_synthetic import export_synthetic
    from beach_referee.video.synthetic import parse_stress

    st = core(request)
    _guard(parse_stress, body.stress or None)
    if not (320 <= body.width <= 1920 and 180 <= body.height <= 1080):
        raise HTTPException(422, "Resolução fora do intervalo")
    lib = st.videos
    job = lib.jobs.get("__synthetic__")
    if job and job["state"] == "running":
        raise HTTPException(409, "Já há um vídeo sendo gerado")
    job = {"state": "running", "message": "Gerando vídeo da simulação..."}
    lib.jobs["__synthetic__"] = job

    def run() -> None:
        try:
            r = export_synthetic(lib.videos, body.seconds, body.width, body.height, 30, body.stress or None)
            name = Path(r["video"]).name
            ann = read_json(Path(r["annotations"]))
            lib.save_annotations("videos", name, ann)
            Path(r["annotations"]).unlink()
            court = read_json(Path(r["court"]))
            Path(r["court"]).unlink()
            court["name"] = "simulacao"
            st.courts.save(court)
            job.update(state="done", message=f"Pronto: {name}", video=name)
        except Exception as e:
            job.update(state="error", message=f"Falhou: {e}")

    threading.Thread(target=run, daemon=True).start()
    return job


@router.get("/synthetic/status")
def synthetic_status(request: Request):
    return _lib(request).jobs.get("__synthetic__") or {"state": "idle"}


# ------------------------------------------------------------------ anotação
@router.get("/annotations/{source}/{name}")
def get_annotations(source: str, name: str, request: Request):
    return _guard(_lib(request).load_annotations, source, name).to_dict()


class AnnotationsIn(BaseModel):
    events: list[dict[str, Any]]
    annotator: str = ""
    source: str = "humano"
    created_at: str | None = None


@router.put("/annotations/{source}/{name}")
def put_annotations(source: str, name: str, body: AnnotationsIn, request: Request):
    return _guard(_lib(request).save_annotations, source, name, body.model_dump()).to_dict()


# ---------------------------------------------------------------- relatório
class ReportIn(BaseModel):
    court: str | None = None  # nome da calibração; vazio = quadra ativa
    skip_s: float = 1.0


@router.post("/report/{source}/{name}")
def start_report(source: str, name: str, body: ReportIn, request: Request):
    st = core(request)
    cal = st.court
    if body.court:
        data = st.courts.get(body.court)
        if data is None:
            raise HTTPException(404, "Calibração não encontrada")
        cal = CourtCalibration.from_dict(data)
    try:
        return _guard(st.videos.start_report, source, name, cal, max(0.0, body.skip_s))
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/report/{source}/{name}/cancel")
def cancel_report(source: str, name: str, request: Request):
    _lib(request).cancel_report(source, name)
    return {"ok": True}


@router.get("/report/{source}/{name}")
def get_report(source: str, name: str, request: Request):
    lib = _lib(request)
    job = lib.jobs.get(lib.key(source, name))
    rep = _guard(lib.report, source, name)
    return {"job": job, **(rep or {"report": None, "markdown": ""})}


@router.get("/report/{source}/{name}/markdown")
def report_markdown_file(source: str, name: str, request: Request):
    lib = _lib(request)
    p = _guard(lib.report_markdown_path, source, name)
    if p is None:
        raise HTTPException(404, "Ainda não há relatório")
    return PlainTextResponse(p.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="relatorio-{lib.key(source, name)}.md"'})

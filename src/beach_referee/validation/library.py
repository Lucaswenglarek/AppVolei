"""Vídeos para validação: lista, quadros exatos, anotações e relatórios em segundo plano.

Pastas (dentro de `data/`):
- videos/       vídeos copiados ou enviados pela interface (.mp4, .avi, .mov, .mkv)
- clips/        clipes gravados pelo próprio sistema (também aparecem aqui)
- annotations/  uma anotação por vídeo (<origem>__<nome>.json)
- reports/      último relatório de cada vídeo (.md e .json)
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import cv2

from beach_referee.court import CourtCalibration
from beach_referee.storage import read_json, safe_name, write_json
from beach_referee.validation.annotations import Annotations
from beach_referee.validation.report import analyze_video_for_report, compare, report_markdown
from beach_referee.video.opencv_source import open_video_file

VIDEO_EXT = (".mp4", ".avi", ".mov", ".mkv", ".m4v")
SOURCES = ("videos", "clips")


class _Reader:
    """Leitor com acesso a quadro exato. Avança em sequência quando possível (rápido e
    preciso); para trás ou longe, reposiciona o arquivo."""

    def __init__(self, path: Path) -> None:
        self.cap = open_video_file(path)
        if not self.cap.isOpened():
            raise FileNotFoundError(str(path))
        self.next = 0
        self.lock = threading.Lock()

    def frame(self, n: int):
        with self.lock:
            if n < self.next or n > self.next + 90:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, n)
                self.next = int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))
                if self.next > n:  # alguns formatos param no quadro-chave seguinte: volta e avança
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, n - 60))
                    self.next = int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))
            img = None
            while self.next <= n:
                ok, img = self.cap.read()
                if not ok:
                    return None
                self.next += 1
            return img

    def close(self) -> None:
        self.cap.release()


class VideoLibrary:
    def __init__(self, data_dir: Path | str) -> None:
        self.data = Path(data_dir)
        self.videos = self.data / "videos"
        self.annotations = self.data / "annotations"
        self.reports = self.data / "reports"
        self._readers: OrderedDict[Path, _Reader] = OrderedDict()
        self._lock = threading.Lock()
        self.jobs: dict[str, dict[str, Any]] = {}
        self._stop: dict[str, bool] = {}

    # -------------------------------------------------------------- vídeos
    def path(self, source: str, name: str) -> Path:
        if source not in SOURCES:
            raise ValueError("origem inválida")
        p = Path(name)
        if p.name != name or p.suffix.lower() not in VIDEO_EXT or safe_name(p.stem) != p.stem:
            raise ValueError("nome de vídeo inválido")
        full = self.data / source / name
        if not full.is_file():
            raise FileNotFoundError(name)
        return full

    def key(self, source: str, name: str) -> str:
        return f"{source}__{Path(name).stem}"

    def info(self, source: str, name: str) -> dict[str, Any]:
        p = self.path(source, name)
        cap = open_video_file(p)
        try:
            if not cap.isOpened():
                raise ValueError(f"Não foi possível abrir o vídeo {name}")
            fps = cap.get(cv2.CAP_PROP_FPS) or 0
            frames = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
            w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        finally:
            cap.release()
        fps = fps if 0 < fps < 1000 else 30.0
        key = self.key(source, name)
        ann = read_json(self.annotations / f"{key}.json")
        rep = read_json(self.reports / f"{key}.json")
        return {
            "source": source,
            "name": name,
            "size_mb": round(p.stat().st_size / 1e6, 1),
            "fps": round(fps, 3),
            "frames": frames,
            "duration_s": round(frames / fps, 1) if fps else None,
            "width": w,
            "height": h,
            "annotation": None if not ann else {
                "events": len(ann.get("events") or []),
                "updated_at": ann.get("updated_at"),
                "source": ann.get("source"),
            },
            "report": None if not rep else _report_summary(rep.get("report") or {}),
            "job": self.jobs.get(key),
        }

    def list(self) -> list[dict[str, Any]]:
        out = []
        for source in SOURCES:
            d = self.data / source
            if not d.exists():
                continue
            for p in sorted(d.iterdir(), key=lambda q: q.stat().st_mtime, reverse=True):
                if p.suffix.lower() in VIDEO_EXT and safe_name(p.stem) == p.stem:
                    try:
                        out.append(self.info(source, p.name))
                    except (OSError, ValueError):
                        continue
        return out

    def frame_jpeg(self, source: str, name: str, n: int, width: int | None = None, quality: int = 85) -> bytes | None:
        p = self.path(source, name)
        with self._lock:
            r = self._readers.get(p)
            if r is None:
                r = _Reader(p)
                self._readers[p] = r
                while len(self._readers) > 3:
                    self._readers.popitem(last=False)[1].close()
            self._readers.move_to_end(p)
        img = r.frame(max(0, int(n)))
        if img is None:
            return None
        if width and 0 < width < img.shape[1]:
            img = cv2.resize(img, (width, round(img.shape[0] * width / img.shape[1])), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        return buf.tobytes() if ok else None

    def release(self, path: Path) -> None:
        with self._lock:
            r = self._readers.pop(path, None)
        if r is not None:
            r.close()

    def save_upload_target(self, filename: str) -> Path:
        p = Path(filename)
        try:
            stem = safe_name(p.stem)[:60]
        except ValueError:
            stem = "video"
        ext = p.suffix.lower()
        if ext not in VIDEO_EXT:
            raise ValueError(f"Formato não aceito ({', '.join(VIDEO_EXT)})")
        self.videos.mkdir(parents=True, exist_ok=True)
        target = self.videos / f"{stem}{ext}"
        i = 2
        while target.exists():
            target = self.videos / f"{stem}-{i}{ext}"
            i += 1
        return target

    def delete(self, source: str, name: str) -> None:
        if source != "videos":
            raise ValueError("Clipes são excluídos na tela Análise")
        p = self.path(source, name)
        self.release(p)
        p.unlink()

    # ---------------------------------------------------------- anotações
    def load_annotations(self, source: str, name: str) -> Annotations:
        info = self.info(source, name)
        data = read_json(self.annotations / f"{self.key(source, name)}.json")
        if data:
            return Annotations.from_dict(data)
        return Annotations(video=name, fps=info["fps"], frames=info["frames"],
                           image_size=(info["width"], info["height"]))

    def save_annotations(self, source: str, name: str, data: dict[str, Any]) -> Annotations:
        info = self.info(source, name)
        ann = Annotations(
            video=name,
            fps=info["fps"],
            frames=info["frames"] or int(data.get("frames") or 0),
            image_size=(info["width"], info["height"]),
            events=list(data.get("events") or []),
            annotator=str(data.get("annotator") or "")[:60],
            source=data.get("source") if data.get("source") in ("humano", "simulacao") else "humano",
            created_at=data.get("created_at") or Annotations(video="", fps=1, frames=0).created_at,
        )
        self.annotations.mkdir(parents=True, exist_ok=True)
        ann.save(self.annotations / f"{self.key(source, name)}.json")
        return ann

    # ---------------------------------------------------------- relatório
    def start_report(self, source: str, name: str, cal: CourtCalibration | None, skip_s: float = 1.0) -> dict[str, Any]:
        key = self.key(source, name)
        if (self.jobs.get(key) or {}).get("state") == "running":
            raise RuntimeError("Relatório já em andamento para este vídeo")
        ann = self.load_annotations(source, name)
        if not ann.events:
            raise ValueError("Anote o vídeo antes de gerar o relatório")
        path = self.path(source, name)
        job = {"state": "running", "progress": 0.0, "started_at": time.time(), "message": "Analisando o vídeo..."}
        self.jobs[key] = job
        self._stop[key] = False

        def progress(n: int, total: int) -> None:
            job["progress"] = round(n / total, 3) if total else 0.0

        def run() -> None:
            try:
                res = analyze_video_for_report(path, cal, progress=progress, should_stop=lambda: self._stop.get(key))
                if self._stop.get(key):
                    job.update(state="cancelled", message="Cancelado")
                    return
                rep = compare(ann, res, cal, skip_s=skip_s)
                rep["court"] = cal.name if cal else None
                rep["video"] = name
                md = report_markdown(rep)
                self.reports.mkdir(parents=True, exist_ok=True)
                write_json(self.reports / f"{key}.json", {"report": rep, "run": res})
                (self.reports / f"{key}.md").write_text(md, encoding="utf-8")
                job.update(state="done", progress=1.0, message="Pronto", finished_at=time.time())
            except Exception as e:  # o erro aparece na interface
                job.update(state="error", message=f"Falhou: {e}")

        threading.Thread(target=run, name=f"report-{key}", daemon=True).start()
        return job

    def cancel_report(self, source: str, name: str) -> None:
        self._stop[self.key(source, name)] = True

    def report(self, source: str, name: str) -> dict[str, Any] | None:
        key = self.key(source, name)
        data = read_json(self.reports / f"{key}.json")
        if not data:
            return None
        md = self.reports / f"{key}.md"
        run = data.get("run") or {}
        fps = float(run.get("fps") or 30.0)
        marks = [{"kind": "contact", "frame": int(c.get("frame_seq", round(c["timestamp"] * fps))),
                  "u": c["image_point"][0], "v": c["image_point"][1], "confidence": c["confidence"]}
                 for c in run.get("contacts", [])]
        marks += [{"kind": "decision", "frame": round(d["timestamp"] * fps), "winner": d["winner_side"],
                   "confidence": d["confidence"]} for d in run.get("decisions", [])]
        return {"report": data["report"], "marks": marks,
                "markdown": md.read_text(encoding="utf-8") if md.exists() else ""}

    def report_markdown_path(self, source: str, name: str) -> Path | None:
        p = self.reports / f"{self.key(source, name)}.md"
        return p if p.exists() else None


def _report_summary(rep: dict[str, Any]) -> dict[str, Any]:
    if not rep:
        return {}
    r, b = rep.get("rallies", {}), rep.get("bounces", {})
    return {
        "auto_wrong": r.get("auto_wrong", 0) + r.get("false_auto", 0),
        "rallies_correct": r.get("correct"),
        "rallies": r.get("decidable"),
        "bounce_recall": b.get("recall"),
        "error_m_p50": b.get("error_m_p50"),
    }

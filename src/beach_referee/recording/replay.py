"""Replay do lance (Fase 6): os últimos segundos da câmera sempre em memória.

A cada decisão da arbitragem (ou pedido do operador) é salvo um trecho de alguns
segundos ANTES e DEPOIS do contato, com os quadros originais em JPEG. A tela da
partida toca o trecho em câmera lenta ou quadro a quadro, e ele pode ser baixado
como vídeo (AVI/MJPG).

Arquivos em `data/replays/`:
- <id>.jpgs   quadros JPEG concatenados (leitura direta por deslocamento)
- <id>.json   índice (deslocamentos, seq, instante), quadro do contato, ponto do contato

Memória: só JPEG (720p ≈ 80–150 KB por quadro; 8 s a 30 fps ≈ 25–35 MB). A
codificação roda numa thread própria; se ela não acompanhar, quadros são
descartados (o replay fica com saltos, a captura nunca atrasa).
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from beach_referee.storage import read_json, safe_name, write_json

log = logging.getLogger(__name__)


class ReplayBuffer:
    def __init__(
        self,
        directory: Path,
        seconds: float = 8.0,
        before_s: float = 3.0,
        after_s: float = 1.5,
        max_width: int = 1280,
        quality: int = 80,
        keep: int = 300,
    ) -> None:
        self.dir = Path(directory)
        self.seconds = seconds
        self.before_s = before_s
        self.after_s = after_s
        self.max_width = max_width
        self.quality = quality
        self.keep = keep
        self._frames: deque[tuple[int, float, bytes]] = deque()  # (seq, monotonic, jpeg)
        self._queue: queue.Queue = queue.Queue(maxsize=8)
        self._pending: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.dropped = 0
        self.fps = 0.0
        self._orig_size: tuple[int, int] | None = None  # tamanho original (pontos do contato vêm nele)
        self.enabled = True

    # -------------------------------------------------------------- controle
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, name="replay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put(None)
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None
        self._flush_pending(force=True)

    def clear_buffer(self) -> None:
        """Câmera trocada: o que está em memória não serve mais."""
        with self._lock:
            self._frames.clear()

    def cut(self) -> None:
        """Mudou a partida: salva os pedidos pendentes e esquece as imagens da anterior."""
        self._flush_pending(force=True)
        self.clear_buffer()

    def delete_of(self, match_id: str) -> None:
        for p in self.dir.glob("replay*.json"):
            if ((read_json(p) or {}).get("meta") or {}).get("match_id") == match_id:
                for ext in (".json", ".jpgs", ".avi"):
                    p.with_suffix(ext).unlink(missing_ok=True)

    def on_frame(self, frame) -> None:
        """Listener do CameraManager (thread de captura): só enfileira."""
        if not self.enabled:
            return
        try:
            self._queue.put_nowait((frame.seq, frame.timestamp, frame.image))
        except queue.Full:
            self.dropped += 1

    # ---------------------------------------------------------------- worker
    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                self._flush_pending()
                continue
            if item is None:
                break
            seq, ts, img = item
            self.add_image(seq, ts, img)

    def add_image(self, seq: int, ts: float, img: np.ndarray) -> None:
        """Codifica e guarda um quadro (também usado diretamente nos testes)."""
        self._orig_size = (img.shape[1], img.shape[0])
        if self.max_width and img.shape[1] > self.max_width:
            h = round(img.shape[0] * self.max_width / img.shape[1])
            img = cv2.resize(img, (self.max_width, h), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if not ok:
            return
        with self._lock:
            if self._frames and seq <= self._frames[-1][0]:
                self._frames.clear()  # sequência recomeçou (outra câmera / vídeo em laço)
            self._frames.append((seq, ts, buf.tobytes()))
            while self._frames and ts - self._frames[0][1] > self.seconds:
                self._frames.popleft()
            if len(self._frames) >= 2:
                span = self._frames[-1][1] - self._frames[0][1]
                self.fps = round((len(self._frames) - 1) / span, 1) if span > 0 else 0.0
        self._flush_pending()

    # ---------------------------------------------------------------- pedidos
    def request(
        self,
        center_seq: int | None,
        label: str = "",
        point: tuple[float, float] | None = None,
        image_size: tuple[int, int] | None = None,
        meta: dict[str, Any] | None = None,
        replay_id: str | None = None,
    ) -> str:
        """Pede o trecho em volta do quadro `center_seq` (None = agora). Devolve o id;
        o arquivo fica pronto quando chegam os quadros de depois (≈ after_s)."""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
        rid = safe_name(replay_id) if replay_id else f"replay-{stamp}"
        with self._lock:
            if center_seq is None:
                center_seq = self._frames[-1][0] if self._frames else 0
            self._pending[rid] = {
                "id": rid,
                "center_seq": int(center_seq),
                "label": label[:120],
                "point": [round(float(point[0]), 1), round(float(point[1]), 1)] if point else None,
                "point_size": list(image_size or self._orig_size or ()) or None,
                "meta": meta or {},
                "requested": time.monotonic(),
                "created_at": datetime.now().isoformat(timespec="seconds"),
            }
        return rid

    def _flush_pending(self, force: bool = False) -> None:
        with self._lock:
            if not self._pending:
                return
            last = self._frames[-1] if self._frames else None
            ready = []
            for rid, p in list(self._pending.items()):
                fps = self.fps or 30.0
                after_frames = int(self.after_s * fps)
                waited = time.monotonic() - p["requested"]
                if force or (last and last[0] >= p["center_seq"] + after_frames) or waited > self.after_s + 3:
                    lo = p["center_seq"] - int(self.before_s * fps)
                    hi = p["center_seq"] + after_frames
                    frames = [f for f in self._frames if lo <= f[0] <= hi]
                    ready.append((p, frames, fps))
                    del self._pending[rid]
        for p, frames, fps in ready:
            try:
                self._save(p, frames, fps)
            except Exception:  # noqa: BLE001 - replay nunca derruba a captura
                log.exception("Falha ao salvar o replay %s", p["id"])

    def _save(self, p: dict[str, Any], frames: list[tuple[int, float, bytes]], fps: float) -> None:
        if not frames:
            log.warning("Replay %s sem quadros (câmera parada?)", p["id"])
            write_json(self.dir / f"{p['id']}.json", {**_public(p), "frames": [], "ready": True, "empty": True})
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        index, offset = [], 0
        with open(self.dir / f"{p['id']}.jpgs", "wb") as f:
            for seq, ts, jpg in frames:
                f.write(jpg)
                index.append([offset, len(jpg), seq, round(ts - frames[0][1], 4)])
                offset += len(jpg)
        first = cv2.imdecode(np.frombuffer(frames[0][2], np.uint8), cv2.IMREAD_COLOR)
        h, w = first.shape[:2]
        point = p["point"]
        if point and p["point_size"]:
            sx, sy = w / p["point_size"][0], h / p["point_size"][1]
            point = [round(point[0] * sx, 1), round(point[1] * sy, 1)]
        center = min(range(len(frames)), key=lambda i: abs(frames[i][0] - p["center_seq"]))
        write_json(self.dir / f"{p['id']}.json", {
            **_public(p),
            "ready": True,
            "fps": fps,
            "size": [w, h],
            "frames": index,
            "center_index": center,
            "point": point,
            "duration_s": round(frames[-1][1] - frames[0][1], 2),
            "bytes": offset,
        })
        self._prune()

    def _prune(self) -> None:
        metas = sorted(self.dir.glob("replay*.json"), key=lambda q: q.stat().st_mtime)
        for meta in metas[: max(0, len(metas) - self.keep)]:
            for ext in (".json", ".jpgs", ".avi"):
                meta.with_suffix(ext).unlink(missing_ok=True)

    # ---------------------------------------------------------------- leitura
    def _meta_path(self, rid: str) -> Path:
        return self.dir / f"{safe_name(rid)}.json"

    def get(self, rid: str) -> dict[str, Any] | None:
        rid = safe_name(rid)
        with self._lock:
            if rid in self._pending:
                return {**_public(self._pending[rid]), "ready": False}
        return read_json(self._meta_path(rid))

    def frame(self, rid: str, i: int) -> bytes | None:
        meta = self.get(rid)
        if not meta or not meta.get("ready") or not (0 <= i < len(meta.get("frames") or [])):
            return None
        off, size = meta["frames"][i][:2]
        with open(self.dir / f"{safe_name(rid)}.jpgs", "rb") as f:
            f.seek(off)
            return f.read(size)

    def video(self, rid: str) -> Path | None:
        """Exporta o trecho como AVI (MJPG), gerado na primeira vez que é pedido."""
        meta = self.get(rid)
        if not meta or not meta.get("ready") or not meta.get("frames"):
            return None
        out = self.dir / f"{safe_name(rid)}.avi"
        if out.exists():
            return out
        w, h = meta["size"]
        tmp = out.with_suffix(".tmp.avi")
        vw = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"MJPG"), float(meta["fps"]), (w, h))
        try:
            for i in range(len(meta["frames"])):
                img = cv2.imdecode(np.frombuffer(self.frame(rid, i), np.uint8), cv2.IMREAD_COLOR)
                vw.write(img)
        finally:
            vw.release()
        tmp.replace(out)
        return out

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.dir.exists():
            return []
        out = []
        for meta in sorted(self.dir.glob("replay*.json"), key=lambda q: q.stat().st_mtime, reverse=True)[:limit]:
            d = read_json(meta)
            if d:
                d.pop("frames", None)
                out.append(d)
        return out

    def status(self) -> dict[str, Any]:
        with self._lock:
            n = len(self._frames)
            span = (self._frames[-1][1] - self._frames[0][1]) if n >= 2 else 0.0
            mb = sum(len(f[2]) for f in self._frames) / 1e6
        return {"enabled": self.enabled, "buffered_s": round(span, 1), "fps": self.fps,
                "memory_mb": round(mb, 1), "dropped": self.dropped, "pending": len(self._pending)}


def _public(p: dict[str, Any]) -> dict[str, Any]:
    return {k: p[k] for k in ("id", "center_seq", "label", "meta", "created_at") if k in p}

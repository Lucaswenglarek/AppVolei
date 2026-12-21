"""Gravação de clipes da câmera (quadros originais, sem sobreposição).

Os clipes formam o conjunto de dados para anotação e treino do detector e
podem ser reanalisados depois (tipo de câmera "Arquivo de vídeo"). A escrita
roda numa thread própria para não atrasar a captura; se o disco não
acompanhar, quadros são descartados e contados.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2

from beach_referee.storage import read_json, safe_name, write_json

log = logging.getLogger(__name__)


class ClipRecorder:
    def __init__(self, directory: Path, max_seconds: float = 600.0) -> None:
        self.dir = Path(directory)
        self.max_seconds = max_seconds
        # ~1,5 s de folga a 30 fps; quadros 1080p ocupam ~6 MB cada na fila
        self._queue: queue.Queue = queue.Queue(maxsize=48)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._active = False
        self._current: dict[str, Any] | None = None

    # -------------------------------------------------------------- controle
    @property
    def active(self) -> bool:
        return self._active

    def start(self, fps: float, label: str = "", max_seconds: float | None = None) -> dict[str, Any]:
        with self._lock:
            if self._active:
                raise RuntimeError("Já existe uma gravação em andamento")
            self.dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            name = f"clipe-{stamp}" + (f"-{safe_name(label)}" if label.strip() else "")
            self._current = {
                "name": name,
                "file": f"{name}.avi",
                "label": label.strip(),
                "fps": float(fps if fps and fps > 0 else 30.0),
                "started_at": datetime.now().isoformat(timespec="seconds"),
                "frames": 0,
                "dropped": 0,
                "max_seconds": float(max_seconds or self.max_seconds),
                "size": None,
            }
            while not self._queue.empty():
                self._queue.get_nowait()
            self._active = True
            self._thread = threading.Thread(target=self._writer, name="clip-writer", daemon=True)
            self._thread.start()
            return dict(self._current)

    def stop(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._active:
                return None
            self._active = False
        self._queue.put(None)  # sinal de fim
        if self._thread:
            self._thread.join(timeout=30)
        cur = self._current
        self._current = None
        return cur

    def on_frame(self, frame) -> None:
        """Listener do CameraManager."""
        if not self._active:
            return
        try:
            self._queue.put_nowait(frame.image)
        except queue.Full:
            if self._current is not None:
                self._current["dropped"] += 1

    def status(self) -> dict[str, Any]:
        cur = self._current
        if not self._active or cur is None:
            return {"active": False}
        return {
            "active": True,
            "name": cur["name"],
            "frames": cur["frames"],
            "dropped": cur["dropped"],
            "seconds": round(cur["frames"] / cur["fps"], 1),
            "max_seconds": cur["max_seconds"],
        }

    # --------------------------------------------------------------- escrita
    def _writer(self) -> None:
        cur = self._current
        assert cur is not None
        path = self.dir / cur["file"]
        writer = None
        t0 = time.monotonic()
        try:
            while True:
                img = self._queue.get()
                if img is None:
                    break
                if writer is None:
                    h, w = img.shape[:2]
                    cur["size"] = [w, h]
                    # MJPG em AVI: suportado por qualquer build do OpenCV, sem codecs extras.
                    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), cur["fps"], (w, h))
                    if not writer.isOpened():
                        log.error("Não foi possível criar o arquivo de vídeo %s", path)
                        self._active = False
                        return
                writer.write(img)
                cur["frames"] += 1
                if cur["frames"] / cur["fps"] >= cur["max_seconds"]:
                    self._active = False
                    break
        finally:
            if writer is not None:
                writer.release()
            cur["elapsed_s"] = round(time.monotonic() - t0, 1)
            cur["duration_s"] = round(cur["frames"] / cur["fps"], 2)
            if path.exists():
                cur["bytes"] = path.stat().st_size
                write_json(self.dir / f"{cur['name']}.json", cur)

    # ---------------------------------------------------------------- listas
    def list(self) -> list[dict[str, Any]]:
        if not self.dir.exists():
            return []
        out = []
        for meta in sorted(self.dir.glob("clipe-*.json"), reverse=True):
            d = read_json(meta)
            if d and (self.dir / d["file"]).exists():
                out.append(d)
        return out

    def path_of(self, name: str) -> Path | None:
        p = self.dir / f"{safe_name(name)}.avi"
        return p if p.exists() else None

    def delete(self, name: str) -> bool:
        ok = False
        for ext in (".avi", ".json"):
            p = self.dir / f"{safe_name(name)}{ext}"
            if p.exists():
                p.unlink()
                ok = True
        return ok

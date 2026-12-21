"""Gravação da partida inteira em MP4, a partir dos quadros que a análise recebe.

- Taxa constante: quadros perdidos são preenchidos com o anterior, para o tempo do vídeo
  bater com o tempo real.
- Um arquivo novo a cada 10 min (ou quando a câmera cai ou muda de resolução): se o
  computador desligar no meio, só a parte em andamento se perde.
- Os arquivos vão para `data/videos`. O nome leva o ID da partida: é por ele que o vídeo
  aparece no *Histórico* de quem a criou. Gravação sem partida só aparece em *Validação*.
- H.264 (PyAV), que toca no navegador. Sem a biblioteca, MPEG-4 Parte 2, para baixar.
"""

from __future__ import annotations

import logging
import queue
import re
import shutil
import threading
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

log = logging.getLogger(__name__)

MIN_FREE_BYTES = 2 * 1024**3
MAX_GAP_S = 2.0
_MATCH_VIDEO = re.compile(r"partida-(\d{8}-\d{6}-[0-9a-f]{4})-.+(?<!\.part)\.mp4")


def match_of(name: str) -> str | None:
    """ID da partida a que o arquivo pertence; None se foi gravado sem partida."""
    m = _MATCH_VIDEO.fullmatch(name)
    return m.group(1) if m else None


class _H264Writer:
    """MP4 em H.264 (PyAV): toca em qualquer navegador e celular."""

    def __init__(self, path: Path, fps: float, size: tuple[int, int]) -> None:
        import av

        self._av = av
        self._size = (size[0] // 2 * 2, size[1] // 2 * 2)  # H.264 pede lados pares
        self._out = av.open(str(path), "w", options={"movflags": "faststart"})
        s = self._out.add_stream("libx264", rate=round(fps))
        s.width, s.height = self._size
        s.pix_fmt = "yuv420p"
        s.options = {"preset": "veryfast", "crf": "23", "g": str(round(fps * 2))}
        self._stream = s

    def write(self, img) -> None:
        w, h = self._size
        frame = self._av.VideoFrame.from_ndarray(np.ascontiguousarray(img[:h, :w]), format="bgr24")
        self._out.mux(self._stream.encode(frame))

    def release(self) -> None:
        try:
            self._out.mux(self._stream.encode(None))
        finally:
            self._out.close()


def open_writer(path: Path, fps: float, size: tuple[int, int]):
    try:
        return _H264Writer(path, fps, size)
    except Exception as e:  # noqa: BLE001 - biblioteca ausente ou bloqueada: ainda grava
        log.warning("Sem H.264 (%s): o vídeo pode não abrir no navegador, só baixando. "
                    "Rode: python -m pip install -e .", e)
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    if not w.isOpened():
        raise RuntimeError("Não foi possível criar o arquivo de vídeo")
    return w


class MatchRecorder:
    def __init__(self, directory: Path, segment_s: float = 600.0, fps: float = 30.0) -> None:
        self.dir = Path(directory)
        self.segment_s = segment_s
        self.fps = fps
        self._queue: queue.Queue = queue.Queue(maxsize=48)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._active = False
        self._error: str | None = None
        self._files: list[str] = []
        self._written = 0
        self._dropped = 0
        self._stamp = ""
        self.match_id: str | None = None

    def start(self, match_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self._active:
                if self.match_id == match_id:
                    return self.status()
                self._finish()  # outra partida: outro vídeo
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=30)
            self.dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.dir).free < MIN_FREE_BYTES:
                raise RuntimeError("Menos de 2 GB livres no disco do computador")
            self._queue = queue.Queue(maxsize=48)
            self._files, self._written, self._dropped, self._error = [], 0, 0, None
            now = datetime.now()
            self.match_id = match_id
            self._stamp = f"{match_id}-{now:%Y%m%d%H%M%S}" if match_id else f"{now:%Y%m%d-%H%M%S}"
            self._active = True
            self._thread = threading.Thread(target=self._run, args=(self._queue,),
                                            name="match-recorder", daemon=True)
            self._thread.start()
            return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._finish()
            return self.status()

    def stop_unless(self, match_id: str | None) -> None:
        """A partida em andamento mudou: a gravação da anterior termina."""
        with self._lock:
            if self._active and self.match_id != match_id:
                self._finish()

    def _finish(self) -> None:
        if self._active:
            self._active = False
            try:
                self._queue.put(None, timeout=5)
            except queue.Full:
                log.error("Gravação travada: o disco não acompanhou")
        if self._thread:
            self._thread.join(timeout=30)

    # --------------------------------------------------------- por partida
    def videos_of(self, match_id: str) -> list[dict[str, Any]]:
        out = []
        for p in sorted(self.dir.glob("partida-*.mp4")):
            if match_of(p.name) == match_id:
                s = p.stat()
                out.append({"name": p.name, "size_mb": round(s.st_size / 1e6, 1),
                            "ended_at": datetime.fromtimestamp(s.st_mtime).astimezone().isoformat()})
        return out

    def count_by_match(self) -> dict[str, int]:
        return dict(Counter(m for p in self.dir.glob("partida-*.mp4") if (m := match_of(p.name))))

    def video_path(self, match_id: str, name: str) -> Path | None:
        p = self.dir / name
        return p if match_of(name) == match_id and p.is_file() else None

    def delete_of(self, match_id: str) -> None:
        for v in self.videos_of(match_id):
            (self.dir / v["name"]).unlink(missing_ok=True)

    def on_frame(self, frame) -> None:
        """Listener do CameraManager: só enfileira."""
        if not self._active:
            return
        t = frame.media_ts if frame.media_ts is not None else frame.timestamp
        try:
            self._queue.put_nowait((t, frame.image))
        except queue.Full:
            self._dropped += 1

    def status(self) -> dict[str, Any]:
        return {"active": self._active, "seconds": round(self._written / self.fps, 1),
                "dropped": self._dropped, "files": list(self._files), "error": self._error}

    # --------------------------------------------------------------- escrita
    def _run(self, q: queue.Queue) -> None:
        writer = None
        tmp = final = size = last = None
        t0, n, part = 0.0, 0, 0

        def close() -> None:
            nonlocal writer
            if writer is not None:
                w, writer = writer, None
                w.release()
                tmp.replace(final)
                self._files.append(final.name)

        try:
            while True:
                try:
                    item = q.get(timeout=MAX_GAP_S)
                except queue.Empty:
                    close()  # câmera parada: fecha o arquivo para não arriscar o que já existe
                    continue
                if item is None:
                    break
                t, img = item
                h, w = img.shape[:2]
                slot = round((t - t0) * self.fps)
                if writer is not None and (size != (w, h) or slot < n - 1 or slot - n > MAX_GAP_S * self.fps
                                           or n >= self.segment_s * self.fps):
                    close()
                if writer is None:
                    if shutil.disk_usage(self.dir).free < MIN_FREE_BYTES:
                        raise RuntimeError("Menos de 2 GB livres no disco do computador")
                    part += 1
                    name = f"partida-{self._stamp}-parte{part:02d}"
                    # ".part" fica fora da lista de vídeos até o arquivo estar completo
                    tmp, final = self.dir / f"{name}.part.mp4", self.dir / f"{name}.mp4"
                    writer = open_writer(tmp, self.fps, (w, h))
                    size, t0, n, slot = (w, h), t, 0, 0
                while n < slot:  # quadros que faltaram: repete o anterior
                    writer.write(last)
                    n += 1
                    self._written += 1
                if n == slot:
                    writer.write(img)
                    n += 1
                    self._written += 1
                last = img
        except Exception as e:  # noqa: BLE001 - a gravação nunca derruba o sistema
            log.exception("Gravação interrompida")
            self._error = str(e)
            self._active = False
        finally:
            try:
                close()
            except OSError as e:
                self._error = str(e)

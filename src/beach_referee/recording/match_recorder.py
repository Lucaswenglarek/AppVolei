"""Gravação da partida inteira em MP4, a partir dos quadros que a análise recebe.

- Taxa constante: quadros perdidos são preenchidos com o anterior, para o tempo do vídeo
  bater com o tempo real.
- Um arquivo novo a cada 10 min (ou quando a câmera cai ou muda de resolução): se o
  computador desligar no meio, só a parte em andamento se perde.
- Os arquivos vão para `data/videos` e aparecem na tela *Validação*.
"""

from __future__ import annotations

import logging
import queue
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2

log = logging.getLogger(__name__)

MIN_FREE_BYTES = 2 * 1024**3
MAX_GAP_S = 2.0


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

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._active:
                return self.status()
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=30)
            self.dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.dir).free < MIN_FREE_BYTES:
                raise RuntimeError("Menos de 2 GB livres no disco do computador")
            self._queue = queue.Queue(maxsize=48)
            self._files, self._written, self._dropped, self._error = [], 0, 0, None
            self._stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            self._active = True
            self._thread = threading.Thread(target=self._run, args=(self._queue,),
                                            name="match-recorder", daemon=True)
            self._thread.start()
            return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._active:
                self._active = False
                try:
                    self._queue.put(None, timeout=5)
                except queue.Full:
                    log.error("Gravação travada: o disco não acompanhou")
            if self._thread:
                self._thread.join(timeout=30)
            return self.status()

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
                writer.release()
                writer = None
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
                    writer = cv2.VideoWriter(str(tmp), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, (w, h))
                    if not writer.isOpened():
                        writer = None
                        raise RuntimeError("Não foi possível criar o arquivo de vídeo")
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

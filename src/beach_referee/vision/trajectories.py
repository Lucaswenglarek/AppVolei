"""Registro das trajetórias da bola (um arquivo por lance rastreado).

Cada trajetória encerrada pelo rastreador vira um JSON em
`data/trajectories/`, exportável em CSV. São os dados de movimento usados
para ajustar a detecção de contato (Fase 3) e para a validação (Fase 5).
"""

from __future__ import annotations

import csv
import io
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from beach_referee.storage import read_json, safe_name, write_json
from beach_referee.vision.interfaces import BallTrack


class TrajectoryRecorder:
    def __init__(self, directory: Path | None, min_measured: int = 8, keep_in_memory: int = 50) -> None:
        self.dir = directory
        self.min_measured = min_measured
        self.keep = keep_in_memory
        self._recent: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self.count = 0

    def add(self, track: BallTrack, meta: dict[str, Any] | None = None) -> dict[str, Any] | None:
        pts = track.points
        measured = [p for p in pts if p.measured]
        if len(measured) < self.min_measured:
            return None
        now = datetime.now(timezone.utc)
        rec_id = f"{now.strftime('%Y%m%d-%H%M%S-%f')[:-3]}-t{track.track_id}"
        duration = pts[-1].t - pts[0].t if len(pts) > 1 else 0.0
        record = {
            "id": rec_id,
            "created_at": now.isoformat(),
            "track_id": track.track_id,
            "duration_s": round(duration, 3),
            "n_points": len(pts),
            "n_measured": len(measured),
            "n_predicted": len(pts) - len(measured),
            "n_maneuvers": sum(1 for p in pts if p.maneuver),
            "max_speed_px_s": round(max((abs(complex(p.vx, p.vy)) for p in pts), default=0.0), 1),
            **(meta or {}),
            "points": [p.to_dict() for p in pts],
        }
        with self._lock:
            self.count += 1
            self._recent.append(record)
            del self._recent[: max(0, len(self._recent) - self.keep)]
        if self.dir is not None:
            write_json(self.dir / f"{safe_name(rec_id)}.json", record)
        return record

    @staticmethod
    def summary(rec: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in rec.items() if k != "points"}

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        if self.dir is not None and self.dir.exists():
            files = sorted(self.dir.glob("*.json"), reverse=True)[:limit]
            out = []
            for f in files:
                rec = read_json(f)
                if rec:
                    out.append(self.summary(rec))
            return out
        with self._lock:
            return [self.summary(r) for r in reversed(self._recent)][:limit]

    def get(self, rec_id: str) -> dict[str, Any] | None:
        with self._lock:
            for r in self._recent:
                if r["id"] == rec_id:
                    return r
        if self.dir is not None:
            try:
                return read_json(self.dir / f"{safe_name(rec_id)}.json")
            except ValueError:
                return None
        return None

    def delete_all(self) -> int:
        n = 0
        with self._lock:
            self._recent.clear()
        if self.dir is not None and self.dir.exists():
            for f in self.dir.glob("*.json"):
                f.unlink()
                n += 1
        return n

    @staticmethod
    def to_csv(rec: dict[str, Any]) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        cols = ["t", "seq", "x", "y", "r", "vx", "vy", "measured", "maneuver", "score"]
        w.writerow(cols)
        for p in rec["points"]:
            w.writerow([p[c] for c in cols])
        return buf.getvalue()

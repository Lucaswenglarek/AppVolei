"""Registro dos contatos detectados (Fase 3).

Cada contato vira uma linha em `contacts.jsonl`, com a evidência completa e,
quando houver, uma imagem recortada do momento do contato (`snapshots/<id>.jpg`)
para a revisão humana. O veredito do operador ("dentro", "fora", "não foi
contato") fica gravado junto: com o tempo, esses rótulos viram dados para medir
a precisão real em quadra.

Nesta fase o registro NÃO altera o placar (isso é a Fase 4).
"""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from beach_referee.vision.interfaces import ContactEvent

log = logging.getLogger(__name__)

VERDICTS = ("in", "out", "no_contact")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class ContactLog:
    def __init__(self, directory: Path | None, keep: int = 500) -> None:
        self.dir = Path(directory) if directory else None
        self.keep = keep
        self._lock = threading.Lock()
        self._items: deque[dict[str, Any]] = deque(maxlen=keep)
        self.version = 0
        if self.dir:
            (self.dir / "snapshots").mkdir(parents=True, exist_ok=True)
            self._load()

    # ------------------------------------------------------------- arquivo
    @property
    def _file(self) -> Path | None:
        return self.dir / "contacts.jsonl" if self.dir else None

    def _load(self) -> None:
        f = self._file
        if f is None or not f.exists():
            return
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                self._items.append(json.loads(line))
            except json.JSONDecodeError:
                log.warning("Linha inválida em %s ignorada", f)

    def _rewrite(self) -> None:
        f = self._file
        if f is None:
            return
        tmp = f.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in self._items), encoding="utf-8")
        tmp.replace(f)

    # ----------------------------------------------------------- operações
    def add(
        self,
        event: ContactEvent,
        review_threshold: float = 0.85,
        meta: dict[str, Any] | None = None,
        snapshot: np.ndarray | None = None,
    ) -> dict[str, Any]:
        d = event.to_dict()
        call = d.get("call") or {}
        reasons = []
        if event.confidence < review_threshold:
            reasons.append("confiança baixa")
        if call.get("near_line"):
            reasons.append("perto da linha")
        if not call:
            reasons.append("sem calibração")
        entry = {
            **d,
            "logged_at": _now(),
            "needs_review": bool(reasons),
            "review_reasons": reasons,
            "verdict": None,
            "reviewed_at": None,
            "snapshot": False,
            **({"meta": meta} if meta else {}),
        }
        if snapshot is not None and self.dir is not None:
            ok, buf = cv2.imencode(".jpg", snapshot, [cv2.IMWRITE_JPEG_QUALITY, 88])
            if ok:
                (self.dir / "snapshots" / f"{event.id}.jpg").write_bytes(buf.tobytes())
                entry["snapshot"] = True
        with self._lock:
            self._items.append(entry)
            if self._file is not None:
                if len(self._items) == self.keep:
                    self._rewrite()  # mantém o arquivo do tamanho da memória
                else:
                    with self._file.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self.version += 1
        return entry

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._items)
        return items[::-1][: max(0, limit)]

    def get(self, contact_id: str) -> dict[str, Any] | None:
        with self._lock:
            return next((i for i in self._items if i["id"] == contact_id), None)

    def snapshot_path(self, contact_id: str) -> Path | None:
        if self.dir is None or self.get(contact_id) is None:
            return None
        p = self.dir / "snapshots" / f"{contact_id}.jpg"
        return p if p.exists() else None

    def set_verdict(self, contact_id: str, verdict: str | None) -> dict[str, Any] | None:
        if verdict is not None and verdict not in VERDICTS:
            raise ValueError(f"Veredito deve ser um de {VERDICTS}")
        with self._lock:
            item = next((i for i in self._items if i["id"] == contact_id), None)
            if item is None:
                return None
            item["verdict"] = verdict
            item["reviewed_at"] = _now() if verdict else None
            self._rewrite()
            self.version += 1
            return item

    def annotate(self, contact_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        """Acrescenta informações a um contato (ex.: a decisão da arbitragem)."""
        with self._lock:
            item = next((i for i in self._items if i["id"] == contact_id), None)
            if item is None:
                return None
            item.update(fields)
            self._rewrite()
            self.version += 1
            return item

    def clear(self) -> int:
        with self._lock:
            n = len(self._items)
            self._items.clear()
            if self.dir is not None:
                self._rewrite()
                for p in (self.dir / "snapshots").glob("*.jpg"):
                    try:
                        p.unlink()
                    except OSError:
                        log.warning("Não foi possível apagar %s", p)
            self.version += 1
        return n

    def stats(self) -> dict[str, Any]:
        with self._lock:
            items = list(self._items)
        calls = [((i.get("call") or {}).get("call")) for i in items]
        reviewed = [i for i in items if i.get("verdict")]
        agree = [
            i for i in reviewed
            if i["verdict"] in ("in", "out") and (i.get("call") or {}).get("call") == i["verdict"]
        ]
        return {
            "total": len(items),
            "in": calls.count("in"),
            "out": calls.count("out"),
            "needs_review": sum(1 for i in items if i.get("needs_review") and not i.get("verdict")),
            "reviewed": len(reviewed),
            "agreement": round(len(agree) / len(reviewed), 3) if reviewed else None,
            "last": items[-1] if items else None,
        }

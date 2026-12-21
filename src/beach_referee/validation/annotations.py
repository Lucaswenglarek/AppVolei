"""Anotação de um vídeo: o que um humano viu, quadro a quadro (o gabarito).

Arquivo JSON (`data/annotations/<video>.json`):

    {
      "format": "beach-referee-annotations", "version": 1,
      "video": "partida.mp4", "fps": 30.0, "frames": 5400,
      "image_size": [1920, 1080],
      "events": [
        {"type": "serve",     "frame": 120, "side": "left"},
        {"type": "touch",     "frame": 160, "side": "right"},
        {"type": "ground",    "frame": 301, "u": 812.5, "v": 640.0, "call": "in", "rally": true},
        {"type": "rally_end", "frame": 301, "winner_side": "left", "reason": "in"}
      ]
    }

Eventos (lado = esquerda/direita NA IMAGEM, como o resto do sistema):
- serve: quadro do toque do saque; lado de quem saca.
- touch: quadro de cada toque de jogador; lado de quem tocou.
- ground: primeiro contato da bola com a areia. (u, v) = CENTRO da bola nesse quadro.
  call: in/out (opcional; sem ele, vem da calibração). rally: false para a bola
  quicando fora de jogo (devolvida ao sacador, aquecimento).
- rally_end: fim do rali; winner_side; reason: in | out | fault (rede, 4 toques,
  antena...) | other. Faltas sem quique não são vistas pelo sistema e ficam fora
  da conta de acerto (aparecem separadas no relatório).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from beach_referee.storage import read_json, write_json

FORMAT = "beach-referee-annotations"
VERSION = 1
EVENT_TYPES = ("serve", "touch", "ground", "rally_end")
SIDES = ("left", "right")
REASONS = ("in", "out", "fault", "other")


class AnnotationError(ValueError):
    pass


def normalize_event(d: dict[str, Any], frames: int | None = None) -> dict[str, Any]:
    """Valida e limpa um evento (descarta campos que não pertencem ao tipo)."""
    typ = d.get("type")
    if typ not in EVENT_TYPES:
        raise AnnotationError(f"Tipo de evento inválido: {typ!r} (use {', '.join(EVENT_TYPES)})")
    try:
        frame = int(d["frame"])
    except (KeyError, TypeError, ValueError) as e:
        raise AnnotationError("Evento sem quadro (frame)") from e
    if frame < 0 or (frames and frame >= frames):
        raise AnnotationError(f"Quadro fora do vídeo: {frame}")
    out: dict[str, Any] = {"type": typ, "frame": frame}
    if typ in ("serve", "touch"):
        if d.get("side") not in SIDES:
            raise AnnotationError(f"{typ}: informe o lado (left/right)")
        out["side"] = d["side"]
    elif typ == "ground":
        try:
            out["u"], out["v"] = round(float(d["u"]), 1), round(float(d["v"]), 1)
        except (KeyError, TypeError, ValueError) as e:
            raise AnnotationError("ground: informe o ponto da bola na imagem (u, v)") from e
        if d.get("call") not in (None, "in", "out"):
            raise AnnotationError("ground: call deve ser in, out ou vazio")
        if d.get("call"):
            out["call"] = d["call"]
        out["rally"] = bool(d.get("rally", True))
    elif typ == "rally_end":
        if d.get("winner_side") not in SIDES:
            raise AnnotationError("rally_end: informe o lado que pontuou (winner_side)")
        out["winner_side"] = d["winner_side"]
        reason = d.get("reason") or "other"
        if reason not in REASONS:
            raise AnnotationError(f"rally_end: motivo inválido {reason!r} (use {', '.join(REASONS)})")
        out["reason"] = reason
    if d.get("note"):
        out["note"] = str(d["note"])[:200]
    if d.get("id"):
        out["id"] = str(d["id"])[:40]
    return out


@dataclass
class Annotations:
    video: str
    fps: float
    frames: int
    image_size: tuple[int, int] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    annotator: str = ""
    source: str = "humano"  # humano | simulacao (gabarito exato)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str | None = None

    def __post_init__(self) -> None:
        if not (0 < float(self.fps) < 1000):
            raise AnnotationError("FPS inválido")
        self.fps = float(self.fps)
        self.frames = int(self.frames)
        self.events = sorted((normalize_event(e, self.frames) for e in self.events), key=_order)

    # ------------------------------------------------------------------ uso
    def t(self, frame: int) -> float:
        return frame / self.fps

    def of(self, typ: str) -> list[dict[str, Any]]:
        return [e for e in self.events if e["type"] == typ]

    def add(self, event: dict[str, Any]) -> dict[str, Any]:
        ev = normalize_event(event, self.frames)
        self.events.append(ev)
        self.events.sort(key=_order)
        return ev

    def counts(self) -> dict[str, int]:
        return {k: len(self.of(k)) for k in EVENT_TYPES}

    # -------------------------------------------------------------- arquivo
    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "version": VERSION,
            "video": self.video,
            "fps": self.fps,
            "frames": self.frames,
            "image_size": list(self.image_size) if self.image_size else None,
            "annotator": self.annotator,
            "source": self.source,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "events": self.events,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Annotations:
        if d.get("format") != FORMAT:
            raise AnnotationError("Arquivo não é uma anotação do Beach Referee")
        if int(d.get("version", 0)) > VERSION:
            raise AnnotationError("Anotação de uma versão mais nova do sistema")
        return cls(
            video=d.get("video", ""),
            fps=d["fps"],
            frames=d["frames"],
            image_size=tuple(d["image_size"]) if d.get("image_size") else None,
            events=list(d.get("events") or []),
            annotator=d.get("annotator", ""),
            source=d.get("source", "humano"),
            created_at=d.get("created_at") or datetime.now(timezone.utc).isoformat(),
            updated_at=d.get("updated_at"),
        )

    @classmethod
    def load(cls, path: Path | str) -> Annotations:
        data = read_json(Path(path))
        if data is None:
            raise AnnotationError(f"Anotação não encontrada: {path}")
        return cls.from_dict(data)

    def save(self, path: Path | str) -> None:
        self.updated_at = datetime.now(timezone.utc).isoformat()
        write_json(Path(path), self.to_dict())


def _order(e: dict[str, Any]) -> tuple[int, int]:
    # no mesmo quadro: toque/saque antes do quique, quique antes do fim do rali
    return e["frame"], {"serve": 0, "touch": 1, "ground": 2, "rally_end": 3}[e["type"]]

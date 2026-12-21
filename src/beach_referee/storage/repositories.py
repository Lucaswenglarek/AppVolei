"""Repositórios de dados locais: configurações, quadras e partidas."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from beach_referee.storage.json_store import read_json, safe_name, write_json

DEFAULT_SETTINGS: dict[str, Any] = {
    "camera": {
        "kind": "synthetic",
        "source": "",
        "width": 1280,
        "height": 720,
        "fps": 30,
        "loop": True,
        "name": "Câmera de demonstração",
    },
    # none | record_full | record_then_analyze  (gravação chega na Fase 6)
    "recording_mode": "none",
    # Decisões automáticas abaixo deste valor vão para revisão humana (Fase 4)
    "review_threshold": 0.85,
    "active_court": None,
    "stream_max_fps": 25,
    "stream_jpeg_quality": 80,
    "default_rules": {},
    # Fase 2: análise de vídeo
    "analysis_enabled": True,
    "detector": "classic",  # classic | onnx
    "onnx_model_path": "",
    "onnx_class_id": 32,  # 32 = "sports ball" no COCO
    "onnx_confidence": 0.25,
    "show_candidates": True,
    # Fase 4: arbitragem automática
    #   off    = só mostra as decisões (placar 100% manual)
    #   assist = toda decisão vira revisão; o operador confirma com um toque (padrão)
    #   auto   = confiança >= review_threshold vai direto ao placar; o resto vira revisão
    "referee_mode": "assist",
    # Fase 6: replay do lance (últimos segundos da câmera em memória)
    "replay_enabled": True,
}


class SettingsRepository:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "settings.json"

    def load(self) -> dict[str, Any]:
        stored = read_json(self.path, {}) or {}
        merged = copy.deepcopy(DEFAULT_SETTINGS)
        for key, value in stored.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(value)
            else:
                merged[key] = value
        return merged

    def save(self, settings: dict[str, Any]) -> None:
        write_json(self.path, settings)


class CourtRepository:
    def __init__(self, data_dir: Path) -> None:
        self.dir = data_dir / "courts"

    def list(self) -> list[dict[str, Any]]:
        if not self.dir.exists():
            return []
        items = []
        for p in sorted(self.dir.glob("*.json")):
            data = read_json(p)
            if data:
                items.append(data)
        return items

    def get(self, name: str) -> dict[str, Any] | None:
        return read_json(self.dir / f"{safe_name(name)}.json")

    def save(self, data: dict[str, Any]) -> None:
        write_json(self.dir / f"{safe_name(data['name'])}.json", data)

    def delete(self, name: str) -> bool:
        p = self.dir / f"{safe_name(name)}.json"
        if p.exists():
            p.unlink()
            return True
        return False


class MatchRepository:
    def __init__(self, data_dir: Path) -> None:
        self.dir = data_dir / "matches"

    def save(self, data: dict[str, Any]) -> None:
        write_json(self.dir / f"{safe_name(data['id'])}.json", data)

    def get(self, match_id: str) -> dict[str, Any] | None:
        return read_json(self.dir / f"{safe_name(match_id)}.json")

    def list(self) -> list[dict[str, Any]]:
        if not self.dir.exists():
            return []
        items = [read_json(p) for p in self.dir.glob("*.json")]
        items = [i for i in items if i]
        items.sort(key=lambda m: m.get("created_at", ""), reverse=True)
        return items

    def delete(self, match_id: str) -> bool:
        p = self.dir / f"{safe_name(match_id)}.json"
        if p.exists():
            p.unlink()
            return True
        return False

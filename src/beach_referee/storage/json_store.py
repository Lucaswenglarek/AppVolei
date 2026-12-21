"""Leitura e escrita atômica de JSON.

A escrita é feita em arquivo temporário e depois renomeada, para que uma queda
de energia no meio de uma partida nunca deixe um arquivo corrompido.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import Any


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def safe_name(name: str) -> str:
    """Converte um nome livre ("Quadra 1 - Copacabana") em nome de arquivo seguro."""
    norm = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", norm).strip("-").lower()
    if not slug:
        raise ValueError("Nome inválido")
    return slug[:64]

"""Senha de acesso ao painel (Fase 6).

- Sem senha definida, o painel fica aberto (uso no computador da quadra).
- Com senha, toda a API, o vídeo e o canal em tempo real exigem a sessão.
- A senha fica só como hash (PBKDF2-SHA256 com sal) em `data/auth.json`, fora das
  configurações que a interface lê.
- A sessão é um cookie HttpOnly assinado (HMAC). Trocar ou remover a senha troca a
  chave e encerra todas as sessões abertas.
- Tentativas erradas: depois de 5 em 1 minuto, o endereço espera 60 s.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from beach_referee.storage import read_json, write_json

COOKIE = "br_session"
SESSION_DAYS = 30
ITERATIONS = 240_000
MIN_LENGTH = 6
MAX_FAILS = 5
FAIL_WINDOW_S = 60.0
LOCK_S = 60.0

# rotas que funcionam sem sessão (a tela de login precisa delas)
PUBLIC_PATHS = frozenset({"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"})


class AuthError(ValueError):
    pass


class AuthManager:
    def __init__(self, data_dir: Path | str) -> None:
        self.path = Path(data_dir) / "auth.json"
        self._lock = threading.Lock()
        self._fails: dict[str, deque[float]] = defaultdict(deque)
        self._locked_until: dict[str, float] = {}
        self._data: dict[str, Any] = read_json(self.path) or {}

    # ------------------------------------------------------------- senha
    @property
    def enabled(self) -> bool:
        return bool(self._data.get("password_hash"))

    @staticmethod
    def _hash(password: str, salt: bytes, iterations: int) -> str:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()

    def verify(self, password: str) -> bool:
        d = self._data
        if not d.get("password_hash"):
            return False
        h = self._hash(password or "", bytes.fromhex(d["salt"]), int(d["iterations"]))
        return hmac.compare_digest(h, d["password_hash"])

    def set_password(self, password: str) -> None:
        if not isinstance(password, str) or len(password) < MIN_LENGTH:
            raise AuthError(f"A senha precisa de pelo menos {MIN_LENGTH} caracteres")
        if len(password) > 200:
            raise AuthError("Senha longa demais")
        salt = secrets.token_bytes(16)
        with self._lock:
            self._data = {
                "password_hash": self._hash(password, salt, ITERATIONS),
                "salt": salt.hex(),
                "iterations": ITERATIONS,
                "secret": secrets.token_hex(32),  # nova chave: sessões antigas caem
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            write_json(self.path, self._data)

    def clear(self) -> None:
        with self._lock:
            self._data = {}
            if self.path.exists():
                self.path.unlink()

    # ------------------------------------------------------------ sessão
    def _sign(self, payload: str) -> str:
        return hmac.new(bytes.fromhex(self._data["secret"]), payload.encode(), hashlib.sha256).hexdigest()

    def issue_token(self, days: float = SESSION_DAYS) -> str:
        if not self.enabled:
            raise AuthError("Nenhuma senha definida")
        payload = f"{int(time.time() + days * 86400)}.{secrets.token_hex(8)}"
        return f"{payload}.{self._sign(payload)}"

    def check_token(self, token: str | None) -> bool:
        if not self.enabled:
            return True
        if not token or token.count(".") != 2:
            return False
        exp, nonce, sig = token.split(".")
        try:
            if int(exp) < time.time():
                return False
        except ValueError:
            return False
        return hmac.compare_digest(sig, self._sign(f"{exp}.{nonce}"))

    # ------------------------------------------------- tentativas erradas
    def wait_seconds(self, client: str) -> int:
        until = self._locked_until.get(client, 0.0)
        return max(0, int(until - time.monotonic() + 0.999))

    def login(self, client: str, password: str) -> str:
        """Confere a senha e devolve o token da sessão. Erro: AuthError (com espera)."""
        if not self.enabled:
            raise AuthError("Nenhuma senha definida")
        wait = self.wait_seconds(client)
        if wait:
            raise AuthError(f"Muitas tentativas. Tente de novo em {wait} s")
        if self.verify(password):
            self._fails.pop(client, None)
            return self.issue_token()
        now = time.monotonic()
        q = self._fails[client]
        q.append(now)
        while q and now - q[0] > FAIL_WINDOW_S:
            q.popleft()
        if len(q) >= MAX_FAILS:
            self._locked_until[client] = now + LOCK_S
            q.clear()
            raise AuthError(f"Senha incorreta. Muitas tentativas: aguarde {int(LOCK_S)} s")
        raise AuthError("Senha incorreta")

    def status(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "updated_at": self._data.get("updated_at")}

"""Contas de usuário: cadastro, conferência de senha e sessão.

Ficam em `data/users.json`, com a senha só como hash. O administrador (`PANEL_USER` com
a senha do painel, ou uma conta marcada como administradora) vê a lista, bloqueia, redefine
senhas e abre ou fecha o cadastro.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from beach_referee.storage import read_json, write_json

USER_ITERATIONS = 240_000
USER_MIN_LENGTH = 8
ADMIN_MIN_LENGTH = 12
PANEL_USER = "lucaswenglarek"  # entra com a senha do painel; ninguém pode cadastrar
MAX_USERS = 300
REGISTER_WINDOW_S = 3600.0
MAX_REGISTER_CLIENT = 5  # cadastros por hora, por endereço
MAX_REGISTER_ALL = 40  # cadastros por hora, somando todos
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{2,19}")
_RESERVED = {PANEL_USER, "admin", "administrador", "painel", "root"}


class UserError(ValueError):
    pass


def hash_password(password: str, salt: bytes, iterations: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations).hex()


def sign(secret: str, payload: str) -> str:
    return hmac.new(bytes.fromhex(secret), payload.encode(), hashlib.sha256).hexdigest()


def issue_token(secret: str, days: float) -> str:
    payload = f"{int(time.time() + days * 86400)}.{secrets.token_hex(8)}"
    return f"{payload}.{sign(secret, payload)}"


def valid_token(token: str | None, secret: str) -> bool:
    if not token or token.count(".") != 2:
        return False
    exp, nonce, sig = token.split(".")
    try:
        if int(exp) < time.time():
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sig.encode(), sign(secret, f"{exp}.{nonce}").encode())


class UserStore:
    def __init__(self, data_dir: Path | str) -> None:
        self.path = Path(data_dir) / "users.json"
        self._lock = threading.Lock()
        data = read_json(self.path) or {}
        self._open: bool = data.get("registration_open", True)
        self._users: dict[str, dict[str, Any]] = {u["id"]: u for u in data.get("users", [])}
        self._registered: deque[tuple[float, str]] = deque()
        self._dummy_salt = secrets.token_bytes(16)

    def _save(self) -> None:
        write_json(self.path, {"registration_open": self._open, "users": list(self._users.values())})

    @staticmethod
    def public(u: dict[str, Any]) -> dict[str, Any]:
        return {**{k: u[k] for k in ("id", "username", "name", "blocked", "created_at")},
                "admin": bool(u.get("admin"))}

    # ---------------------------------------------------------- cadastro
    @property
    def registration_open(self) -> bool:
        return self._open

    def set_registration(self, is_open: bool) -> None:
        with self._lock:
            self._open = is_open
            self._save()

    @staticmethod
    def _credentials(password: str, admin: bool = False) -> dict[str, Any]:
        need = ADMIN_MIN_LENGTH if admin else USER_MIN_LENGTH
        if len(password) < need:
            raise UserError(f"A senha precisa de pelo menos {need} caracteres")
        if len(password) > 200:
            raise UserError("Senha longa demais")
        salt = secrets.token_bytes(16)
        return {"password_hash": hash_password(password, salt, USER_ITERATIONS), "salt": salt.hex(),
                "iterations": USER_ITERATIONS, "strong": len(password) >= ADMIN_MIN_LENGTH,
                "secret": secrets.token_hex(32)}

    def register(self, client: str, username: str, name: str, password: str) -> dict[str, Any]:
        username = username.strip().lower()
        name = " ".join(name.split())[:40] or username
        with self._lock:
            if not self._open:
                raise UserError("O cadastro está fechado. Peça a quem organiza")
            if not _USERNAME.fullmatch(username) or username in _RESERVED:
                raise UserError("Usuário: de 3 a 20 letras sem acento, números, ponto, hífen ou _")
            if any(u["username"] == username for u in self._users.values()):
                raise UserError("Esse usuário já existe. Escolha outro")
            now = time.monotonic()
            while self._registered and now - self._registered[0][0] > REGISTER_WINDOW_S:
                self._registered.popleft()
            mine = sum(c == client for _, c in self._registered)
            if (mine >= MAX_REGISTER_CLIENT or len(self._registered) >= MAX_REGISTER_ALL
                    or len(self._users) >= MAX_USERS):
                raise UserError("Muitos cadastros por enquanto. Tente mais tarde")
            user = {"id": secrets.token_hex(8), "username": username, "name": name, "blocked": False,
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), **self._credentials(password)}
            self._registered.append((now, client))
            self._users[user["id"]] = user
            self._save()
            return user

    # ------------------------------------------------------------ sessão
    def _matches(self, u: dict[str, Any], password: str) -> bool:
        h = hash_password(password, bytes.fromhex(u["salt"]), int(u["iterations"]))
        return hmac.compare_digest(h, u["password_hash"])

    def check(self, username: str, password: str) -> dict[str, Any] | None:
        username = username.strip().lower()
        u = next((u for u in list(self._users.values()) if u["username"] == username), None)
        if u is None:
            hash_password(password, self._dummy_salt, USER_ITERATIONS)  # mesmo tempo de resposta
            return None
        if not self._matches(u, password):
            return None
        if "strong" not in u:  # contas criadas antes de existir administrador por conta
            with self._lock:
                u["strong"] = len(password) >= ADMIN_MIN_LENGTH
                self._save()
        return u

    @staticmethod
    def token(u: dict[str, Any], days: float) -> str:
        return f"{u['id']}~{issue_token(u['secret'], days)}"

    def from_token(self, token: str | None) -> dict[str, Any] | None:
        uid, sep, rest = (token or "").partition("~")
        u = self._users.get(uid) if sep else None
        return u if u and not u["blocked"] and valid_token(rest, u["secret"]) else None

    # ------------------------------------------------------ administração
    def get(self, uid: str | None) -> dict[str, Any] | None:
        return self._users.get(uid) if uid else None

    def exists(self, username: str) -> bool:
        username = username.strip().lower()
        return any(u["username"] == username for u in list(self._users.values()))

    def list(self) -> list[dict[str, Any]]:
        return sorted((self.public(u) for u in list(self._users.values())), key=lambda u: u["username"])

    def change_password(self, uid: str, new: str, current: str | None = None) -> dict[str, Any]:
        """Troca a senha e encerra as sessões da conta. `current` None: feito pelo administrador."""
        with self._lock:
            u = self._users[uid]
            if current is not None and not self._matches(u, current):
                raise UserError("Senha atual incorreta")
            u.update(self._credentials(new, bool(u.get("admin"))))
            self._save()
            return u

    def set_blocked(self, uid: str, blocked: bool) -> None:
        with self._lock:
            self._users[uid]["blocked"] = blocked
            self._save()

    def set_admin(self, uid: str, admin: bool) -> None:
        with self._lock:
            u = self._users[uid]
            if admin and not u.get("strong"):
                raise UserError(f"Para ser administradora, a conta precisa de uma senha de {ADMIN_MIN_LENGTH} "
                                "caracteres ou mais. Troque a senha dela e tente de novo")
            u["admin"] = admin
            self._save()

    def delete(self, uid: str) -> None:
        with self._lock:
            del self._users[uid]
            self._save()

"""Senha de acesso ao painel (Fase 6).

- Sem senha definida, o painel fica aberto (uso no computador da quadra).
- Com senha, toda a API, o vídeo e o canal em tempo real exigem a sessão.
- A senha fica só como hash (PBKDF2-SHA256 com sal) em `data/auth.json`, fora das
  configurações que a interface lê.
- A sessão é um cookie HttpOnly assinado (HMAC). Trocar ou remover a senha troca a
  chave e encerra todas as sessões abertas.
- Senha da partida (opcional): dá acesso só à partida em andamento (filmar, acompanhar,
  marcar e revisar pontos). Vale até trocar de partida, trocar a senha ou removê-la.
- Tentativas erradas: depois de 5 em 1 minuto, o endereço espera 60 s; muitas erradas
  somando todos os endereços travam novas entradas por 60 s (quem já entrou não é afetado).
- Pela internet (Tailscale Funnel): sem senha ninguém entra, e a senha do painel só vale com
  12 caracteres ou mais.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from beach_referee.api.users import PANEL_USER, UserStore, hash_password, issue_token, valid_token
from beach_referee.storage import read_json, write_json

COOKIE = "br_session"  # administrador ou conta
MATCH_COOKIE = "br_match"  # entrou com ID e senha da partida
SESSION_DAYS = 30
MATCH_SESSION_DAYS = 2
SAME_PASSWORD = "Use uma senha diferente da senha do painel"
ITERATIONS = 240_000
MIN_LENGTH = 6
INTERNET_MIN_LENGTH = 12
MAX_FAILS = 5
MAX_FAILS_ALL = 60  # somando todos os endereços
MAX_CLIENTS = 5000
FAIL_WINDOW_S = 60.0
LOCK_S = 60.0

# rotas que funcionam sem sessão (a tela de login precisa delas)
# o que a senha da partida libera; todo o resto exige a senha do painel
_ID = r"[A-Za-z0-9_-]+"
_MATCH_ALLOWED = {
    "GET": re.compile(rf"/api/(match|referee|court|vision/status|vision/contacts/{_ID}/snapshot"
                      rf"|replays/{_ID}(/frame/\d+|/video)?|camera/(status|stream\.mjpg|snapshot\.jpg)"
                      r"|phone/recording)"),
    "POST": re.compile(rf"/api/(match/(point|undo|swap-sides|pause|resume)|match/points/{_ID}/correct"
                       rf"|match/reviews/({_ID}/resolve|discard-all)|replays|referee/rally(/end)?"
                       r"|phone/recording/(start|stop))"),
}


_CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sem 0/O, 1/I/L


def match_code(match_id: str) -> str:
    """ID curto da partida, para digitar no celular. Não é segredo: a senha é que protege."""
    n = int.from_bytes(hashlib.sha256(match_id.encode()).digest()[:8], "big")
    out = ""
    for _ in range(5):
        n, r = divmod(n, len(_CODE_CHARS))
        out += _CODE_CHARS[r]
    return out


# o que qualquer conta pode fazer; as rotas mostram só as partidas dela
_USER_ALLOWED = {
    "GET": re.compile(rf"/api/(match|presets|matches(/{_ID}(/report\.csv|/videos(/[A-Za-z0-9_.-]+)?)?)?"
                      rf"|replays/{_ID}(/frame/\d+|/video)?)"),
    "POST": re.compile(r"/api/match"),
    "DELETE": re.compile(rf"/api/matches/{_ID}(/videos/[A-Za-z0-9_.-]+)?"),
    "PUT": re.compile(r"/api/users/me/password"),
}
# a mais, para quem criou a partida em andamento
_OWNER_ALLOWED = {
    "GET": re.compile(r"/api/auth/match"),
    "POST": re.compile(r"/api/match/(end|reset|close|video)"),
    "PUT": re.compile(r"/api/auth/match"),
}


def allows(role: str, in_match: bool, owner: bool, method: str, path: str) -> bool:
    rules = [_MATCH_ALLOWED] * in_match + [_USER_ALLOWED] * (role == "user") + [_OWNER_ALLOWED] * owner
    return role == "full" or any(r[method].fullmatch(path) for r in rules if method in r)


PUBLIC_PATHS = frozenset({"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout",
                          "/api/users/register"})


class AuthError(ValueError):
    pass


class AuthManager:
    def __init__(self, data_dir: Path | str) -> None:
        self.path = Path(data_dir) / "auth.json"
        self._lock = threading.Lock()
        self._fails: dict[str, deque[float]] = defaultdict(deque)
        self._locked_until: dict[str, float] = {}
        self._all_fails: deque[float] = deque()
        self._login_lock = threading.Lock()  # uma conferência por vez: sem tentativas em paralelo
        self.users = UserStore(data_dir)
        self._data: dict[str, Any] = read_json(self.path) or {}

    # ------------------------------------------------------------- senha
    @property
    def enabled(self) -> bool:
        return bool(self._data.get("password_hash"))

    @property
    def strong(self) -> bool:
        """Senha do painel longa o bastante para o acesso pela internet."""
        return bool(self._data.get("strong"))

    def verify(self, password: str) -> bool:
        d = self._data
        if not d.get("password_hash"):
            return False
        h = hash_password(password or "", bytes.fromhex(d["salt"]), int(d["iterations"]))
        return hmac.compare_digest(h, d["password_hash"])

    @staticmethod
    def _check_new(password: str) -> None:
        if not isinstance(password, str) or len(password) < MIN_LENGTH:
            raise AuthError(f"A senha precisa de pelo menos {MIN_LENGTH} caracteres")
        if len(password) > 200:
            raise AuthError("Senha longa demais")

    def set_password(self, password: str) -> None:
        self._check_new(password)
        salt = secrets.token_bytes(16)
        with self._lock:
            self._data = {
                "password_hash": hash_password(password, salt, ITERATIONS),
                "salt": salt.hex(),
                "iterations": ITERATIONS,
                "strong": len(password) >= INTERNET_MIN_LENGTH,
                "secret": secrets.token_hex(32),  # nova chave: sessões antigas caem
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            write_json(self.path, self._data)

    def clear(self) -> None:
        with self._lock:
            self._data = {}
            if self.path.exists():
                self.path.unlink()

    # -------------------------------------------------- senha da partida
    @property
    def match_id(self) -> str | None:
        """Partida que tem senha própria (pode já não ser a que está em andamento)."""
        return (self._data.get("match") or {}).get("id")

    def set_match_password(self, match_id: str, password: str) -> None:
        if not self.enabled:
            raise AuthError("Defina antes a senha do painel (Configurações): sem ela o painel é aberto a todos")
        self._check_new(password)
        salt = secrets.token_bytes(16)
        entry = {"id": match_id, "password_hash": hash_password(password, salt, ITERATIONS), "salt": salt.hex(),
                 "iterations": ITERATIONS, "secret": secrets.token_hex(32)}
        with self._lock:
            self._data = {**self._data, "match": entry}
            write_json(self.path, self._data)

    def clear_match_password(self) -> None:
        with self._lock:
            if self._data.pop("match", None) is not None:
                write_json(self.path, self._data)

    def _verify_match(self, password: str, match_id: str | None) -> bool:
        d = self._data.get("match")
        if not d or d["id"] != match_id:
            return False
        h = hash_password(password or "", bytes.fromhex(d["salt"]), int(d["iterations"]))
        return hmac.compare_digest(h, d["password_hash"])

    # ------------------------------------------------------------ sessão
    def issue_token(self, days: float = SESSION_DAYS) -> str:
        if not self.enabled:
            raise AuthError("Nenhuma senha definida")
        return issue_token(self._data["secret"], days)

    def user_token(self, user: dict[str, Any]) -> str:
        return self.users.token(user, SESSION_DAYS)

    def check_match_token(self, token: str | None, match_id: str | None) -> bool:
        d = self._data.get("match")
        return bool(d and d["id"] == match_id and valid_token(token, d["secret"]))

    def check_token(self, token: str | None) -> bool:
        """Sessão do painel (acesso completo)."""
        return not self.enabled or valid_token(token, self._data["secret"])

    # ------------------------------------------------- tentativas erradas
    def wait_seconds(self, client: str) -> int:
        until = self._locked_until.get(client, 0.0)
        return max(0, int(until - time.monotonic() + 0.999))

    @staticmethod
    def client_key(client: str) -> str:
        """Em IPv6 cada pessoa controla uma faixa /64 inteira: conta como um endereço só."""
        try:
            ip = ipaddress.ip_address(client)
        except ValueError:
            return client
        if ip.version == 6:
            if ip.ipv4_mapped:
                return str(ip.ipv4_mapped)
            return str(ipaddress.ip_network(f"{ip}/64", strict=False))
        return client

    def _prune(self, now: float) -> None:
        while self._all_fails and now - self._all_fails[0] > FAIL_WINDOW_S:
            self._all_fails.popleft()
        if len(self._fails) + len(self._locked_until) > MAX_CLIENTS:
            for k in [k for k, q in self._fails.items() if not q or now - q[-1] > FAIL_WINDOW_S]:
                del self._fails[k]
            for k in [k for k, t in self._locked_until.items() if t < now]:
                del self._locked_until[k]

    def login(self, client: str, password: str, match_id: str | None = None, code: str = "",
              username: str = "", allow_panel: bool = True) -> str:
        with self._login_lock:
            return self._login(self.client_key(client), password, match_id, code, username, allow_panel)

    def _login(self, client: str, password: str, match_id: str | None = None, code: str = "",
               username: str = "", allow_panel: bool = True) -> str:
        """Confere a senha e devolve o token da sessão. Erro: AuthError (com espera).

        Com `code` (ID da partida) vale a senha da partida; com `username`, a da conta; sem os
        dois, a do painel."""
        if not self.enabled:
            raise AuthError("Nenhuma senha definida")
        wait = self.wait_seconds(client)
        if wait:
            raise AuthError(f"Muitas tentativas. Tente de novo em {wait} s")
        now = time.monotonic()
        self._prune(now)
        if len(self._all_fails) >= MAX_FAILS_ALL:
            raise AuthError("Muitas tentativas erradas no painel. Tente de novo em 1 minuto")
        code = code.strip().upper()
        username = username.strip()
        panel = not username or username.lower() == PANEL_USER
        if not code and panel and allow_panel and self.verify(password):
            self._fails.pop(client, None)
            return self.issue_token()
        # o nome do administrador pode ter sido cadastrado antes de ser reservado
        if username and not code and (not panel or self.users.exists(username)):
            user = self.users.check(username, password)
            if user:
                self._fails.pop(client, None)
                if user["blocked"]:
                    raise AuthError("Esta conta está bloqueada. Fale com quem organiza")
                return self.user_token(user)
        if code and match_id and code == match_code(match_id) and self._verify_match(password, match_id):
            self._fails.pop(client, None)
            return issue_token(self._data["match"]["secret"], MATCH_SESSION_DAYS)
        wrong = "ID ou senha da partida incorretos" if code else (
            "Usuário ou senha incorretos" if username else "Senha incorreta")
        self._all_fails.append(now)
        q = self._fails[client]
        q.append(now)
        while q and now - q[0] > FAIL_WINDOW_S:
            q.popleft()
        if len(q) >= MAX_FAILS:
            self._locked_until[client] = now + LOCK_S
            q.clear()
            raise AuthError(f"{wrong}. Muitas tentativas: aguarde {int(LOCK_S)} s")
        raise AuthError(wrong)

    def status(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "updated_at": self._data.get("updated_at")}

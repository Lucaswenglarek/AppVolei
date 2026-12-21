from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import Request
from starlette.requests import HTTPConnection

from beach_referee.api.auth import COOKIE, MATCH_COOKIE
from beach_referee.api.state import AppState


def core(request: Request) -> AppState:
    return request.app.state.core


def from_internet(conn: HTTPConnection) -> bool:
    """Pedido vindo do Tailscale Funnel. O próprio Tailscale põe este cabeçalho e apaga o que
    vier de fora; pela rede Tailscale ou no computador ele não existe."""
    return "tailscale-funnel-request" in conn.headers


@dataclass(frozen=True)
class Access:
    role: str  # "full" (administrador), "user" (conta) ou "match" (só ID + senha da partida)
    in_match: bool  # pode ver, filmar e marcar pontos na partida em andamento
    owner: bool = False  # criou a partida em andamento
    user: dict[str, Any] | None = None


def get_access(conn: HTTPConnection) -> Access | None:
    """Quem está pedindo (HTTP ou WebSocket). None: ninguém reconhecido."""
    st: AppState = conn.app.state.core
    if from_internet(conn) and not st.auth.enabled:
        return None  # painel sem senha nunca fica aberto à internet
    session = conn.cookies.get(COOKIE)
    if st.auth.check_token(session):
        return Access("full", True)
    match = st.match
    invited = st.auth.check_match_token(conn.cookies.get(MATCH_COOKIE), match.id if match else None)
    user = st.auth.users.from_token(session)
    if user and user.get("admin"):
        return Access("full", True, user=user)
    if user:
        owner = match is not None and match.owner == user["id"]
        return Access("user", owner or invited, owner, user)
    return Access("match", True) if invited else None


def can_see_match(conn: HTTPConnection) -> bool:
    who = get_access(conn)
    return who is not None and who.in_match


def is_mine(conn: HTTPConnection, owner: str | None) -> bool:
    """Partidas e vídeos são só de quem criou. Os sem dono são do administrador."""
    who = get_access(conn)
    if who is None:
        return False
    return (who.user is not None and owner == who.user["id"]) or (who.role == "full" and owner is None)

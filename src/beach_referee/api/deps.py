from __future__ import annotations

from fastapi import Request
from starlette.requests import HTTPConnection

from beach_referee.api.auth import COOKIE
from beach_referee.api.state import AppState


def core(request: Request) -> AppState:
    return request.app.state.core


def from_internet(conn: HTTPConnection) -> bool:
    """Pedido vindo do Tailscale Funnel. O próprio Tailscale põe este cabeçalho e apaga o que
    vier de fora; pela rede Tailscale ou no computador ele não existe."""
    return "tailscale-funnel-request" in conn.headers


def access_scope(conn: HTTPConnection) -> str | None:
    """"full", "match" ou None para um pedido HTTP ou WebSocket."""
    st = conn.app.state.core
    if from_internet(conn) and not st.auth.enabled:
        return None  # painel sem senha nunca fica aberto à internet
    return st.access(conn.cookies.get(COOKIE))

from __future__ import annotations

from fastapi import Request

from beach_referee.api.state import AppState


def core(request: Request) -> AppState:
    return request.app.state.core

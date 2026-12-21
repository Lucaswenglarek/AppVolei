"""API da senha de acesso (Fase 6)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from beach_referee.api.auth import COOKIE, SESSION_DAYS, AuthError, match_code
from beach_referee.api.deps import access_scope, core, from_internet

router = APIRouter(prefix="/api/auth", tags=["acesso"])


def _client(request: Request) -> str:
    return request.client.host if request.client else "?"


def _set_cookie(request: Request, resp: Response, token: str) -> None:
    # atrás do Tailscale Serve o uvicorn lê o X-Forwarded-Proto e o esquema chega como https
    resp.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
                    secure=request.url.scheme == "https", path="/")


@router.get("/status")
def status(request: Request):
    st = core(request)
    scope = access_scope(request)
    return {**st.auth.status(), "logged_in": scope is not None, "scope": scope,
            "match_code": match_code(st.match_id) if scope and st.match_id else None}


class LoginIn(BaseModel):
    password: str
    code: str = ""  # ID da partida; vazio = senha do painel


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    st = core(request)
    if from_internet(request) and not body.code and not st.auth.strong:
        raise HTTPException(403, "Pela internet, a senha do painel precisa de 12 caracteres ou mais. "
                                 "Troque-a no computador, em Configurações, ou entre com o ID da partida")
    try:
        token = st.auth.login(_client(request), body.password, st.match_id, body.code)
    except AuthError as e:
        raise HTTPException(401, str(e)) from e
    _set_cookie(request, response, token)
    return {"ok": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


class PasswordIn(BaseModel):
    current: str = ""
    new: str


@router.put("/password")
def set_password(body: PasswordIn, request: Request, response: Response):
    """Define ou troca a senha. Trocar exige a senha atual; todas as outras sessões caem."""
    auth = core(request).auth
    if auth.enabled and not auth.verify(body.current):
        raise HTTPException(403, "Senha atual incorreta")
    try:
        auth.set_password(body.new)
    except AuthError as e:
        raise HTTPException(422, str(e)) from e
    _set_cookie(request, response, auth.issue_token())  # quem trocou continua dentro
    return auth.status()


class MatchPasswordIn(BaseModel):
    password: str = ""  # vazio = remover


@router.get("/match")
def match_access(request: Request):
    st = core(request)
    return {"enabled": st.match_id is not None and st.auth.match_id == st.match_id,
            "code": match_code(st.match_id) if st.match_id else None}


@router.put("/match")
def set_match_access(body: MatchPasswordIn, request: Request):
    """Senha só para a partida em andamento. Definir de novo encerra quem entrou com a anterior."""
    st = core(request)
    if st.match_id is None:
        raise HTTPException(409, "Nenhuma partida em andamento")
    try:
        if body.password:
            st.auth.set_match_password(st.match_id, body.password)
        else:
            st.auth.clear_match_password()
    except AuthError as e:
        raise HTTPException(422, str(e)) from e
    return match_access(request)


class RemoveIn(BaseModel):
    current: str


@router.post("/password/remove")
def remove_password(body: RemoveIn, request: Request, response: Response):
    auth = core(request).auth
    if not auth.enabled:
        return auth.status()
    if not auth.verify(body.current):
        raise HTTPException(403, "Senha atual incorreta")
    auth.clear()
    response.delete_cookie(COOKIE, path="/")
    return auth.status()

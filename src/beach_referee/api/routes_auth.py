"""API da senha de acesso (Fase 6)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from beach_referee.api.auth import (
    COOKIE,
    MATCH_COOKIE,
    MATCH_SESSION_DAYS,
    SAME_PASSWORD,
    SESSION_DAYS,
    AuthError,
    match_code,
)
from beach_referee.api.deps import core, from_internet, get_access
from beach_referee.api.users import PANEL_USER

router = APIRouter(prefix="/api/auth", tags=["acesso"])


def client_of(request: Request) -> str:
    return request.client.host if request.client else "?"


def set_session(request: Request, resp: Response, token: str, name: str = COOKIE, days: int = SESSION_DAYS) -> None:
    # atrás do Tailscale Serve o uvicorn lê o X-Forwarded-Proto e o esquema chega como https
    resp.set_cookie(name, token, max_age=days * 86400, httponly=True, samesite="strict",
                    secure=request.url.scheme == "https", path="/")


@router.get("/status")
def status(request: Request):
    st = core(request)
    who = get_access(request)
    user = who.user if who else None
    return {
        **st.auth.status(),
        "logged_in": who is not None,
        "scope": who.role if who else None,
        "in_match": bool(who and who.in_match and st.match_id),
        "owner": bool(who and who.owner),
        "user": st.auth.users.public(user) if user else None,
        "registration_open": st.auth.enabled and st.auth.users.registration_open,
        "match_code": match_code(st.match_id) if who and who.in_match and st.match_id else None,
    }


class LoginIn(BaseModel):
    password: str
    code: str = ""  # ID da partida
    username: str = ""  # conta; PANEL_USER ou vazio (sem ID): senha do painel


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    st = core(request)
    panel = body.username.strip().lower() in ("", PANEL_USER)
    weak = from_internet(request) and not st.auth.strong
    if weak and panel and not body.code and not st.auth.users.exists(body.username):
        raise HTTPException(403, "Pela internet, a senha do painel precisa de 12 caracteres ou mais. "
                                 "Troque-a no computador, em Configurações, ou entre com o ID da partida")
    try:
        token = st.auth.login(client_of(request), body.password, st.match_id, body.code, body.username,
                              allow_panel=not weak)
    except AuthError as e:
        raise HTTPException(401, str(e)) from e
    if body.code.strip():  # a sessão da conta, se houver, continua
        set_session(request, response, token, MATCH_COOKIE, MATCH_SESSION_DAYS)
    else:
        set_session(request, response, token)
    return {"ok": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    response.delete_cookie(MATCH_COOKIE, path="/")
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
    set_session(request, response, auth.issue_token())  # quem trocou continua dentro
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
    who = get_access(request)
    # só o administrador recebe este aviso: para uma conta, ele revelaria a senha do painel
    if body.password and who and who.role == "full" and st.auth.verify(body.password):
        raise HTTPException(422, SAME_PASSWORD)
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

"""Contas: cadastro, a própria conta e a administração."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from beach_referee.api.auth import AuthManager
from beach_referee.api.deps import core, get_access
from beach_referee.api.routes_auth import client_of, set_session
from beach_referee.api.users import UserError

router = APIRouter(prefix="/api/users", tags=["contas"])


class RegisterIn(BaseModel):
    username: str = Field(max_length=40)
    name: str = Field(default="", max_length=80)
    password: str


@router.post("/register")
def register(body: RegisterIn, request: Request, response: Response):
    auth = core(request).auth
    if not auth.enabled:
        raise HTTPException(409, "Antes, defina a senha do painel no computador")
    try:
        user = auth.users.register(AuthManager.client_key(client_of(request)),
                                   body.username, body.name, body.password)
    except UserError as e:
        raise HTTPException(422, str(e)) from e
    set_session(request, response, auth.user_token(user))
    return auth.users.public(user)


class MyPasswordIn(BaseModel):
    current: str
    new: str


@router.put("/me/password")
def my_password(body: MyPasswordIn, request: Request, response: Response):
    auth, a = core(request).auth, get_access(request)
    if a is None or a.user is None:
        raise HTTPException(404, "Entre com a sua conta")
    try:
        user = auth.users.change_password(a.user["id"], body.new, body.current)
    except UserError as e:
        raise HTTPException(422, str(e)) from e
    set_session(request, response, auth.user_token(user))
    return {"ok": True}


# ----------------------------------------------------------- administrador
@router.get("")
def list_users(request: Request):
    users = core(request).auth.users
    return {"registration_open": users.registration_open, "users": users.list()}


class RegistrationIn(BaseModel):
    open: bool


@router.put("/registration")
def set_registration(body: RegistrationIn, request: Request):
    core(request).auth.users.set_registration(body.open)
    return list_users(request)


class UserPatch(BaseModel):
    blocked: bool | None = None
    admin: bool | None = None
    password: str | None = None


def _existing(request: Request, uid: str):
    users = core(request).auth.users
    if users.get(uid) is None:
        raise HTTPException(404, "Conta não encontrada")
    return users


@router.put("/{uid}")
def update_user(uid: str, body: UserPatch, request: Request):
    users = _existing(request, uid)
    try:
        if body.password is not None:
            users.change_password(uid, body.password)
        if body.admin is not None:
            users.set_admin(uid, body.admin)
        if body.blocked is not None:
            users.set_blocked(uid, body.blocked)
    except UserError as e:
        raise HTTPException(422, str(e)) from e
    return list_users(request)


@router.delete("/{uid}")
def delete_user(uid: str, request: Request):
    """Apaga a conta com as partidas e os vídeos dela, que ninguém mais poderia ver."""
    st, users = core(request), _existing(request, uid)
    users.set_blocked(uid, True)
    try:
        for d in st.matches.list():
            if d.get("owner") == uid:
                st.delete_match(d["id"])
    except OSError as e:
        raise HTTPException(409, "Um vídeo da conta está em uso. A conta ficou bloqueada; tente excluir de novo") from e
    users.delete(uid)
    return list_users(request)

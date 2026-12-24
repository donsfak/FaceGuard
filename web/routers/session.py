"""Connexion / déconnexion de l'opérateur."""

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

import auth
from deps import client_ip, get_audit

router = APIRouter(prefix="/api/session", tags=["session"])


class LoginBody(BaseModel):
    password: str = ""


@router.get("")
def session_state(request: Request):
    role = auth.session_role(request)
    return {"authenticated": role is not None, "role": role.value if role else None}


@router.post("", status_code=204)
def login(body: LoginBody, request: Request):
    ip = client_ip(request)
    if auth.throttle.blocked(ip):
        if auth.throttle.should_report_blocked(ip):
            get_audit(request).log("login_blocked")
        raise HTTPException(status_code=429, detail="Trop de tentatives. Réessayez dans quelques minutes.")
    role = auth.check_password(body.password)
    if role is None:
        auth.throttle.record_failure(ip)
        get_audit(request).log("login_failed")
        raise HTTPException(status_code=401, detail="Mot de passe incorrect.")
    auth.throttle.reset(ip)
    auth.open_session(request, role)
    get_audit(request).log("login")
    return Response(status_code=204)


@router.delete("", status_code=204)
def logout(request: Request):
    if auth.is_authenticated(request):
        get_audit(request).log("logout")
    auth.close_session(request)
    return Response(status_code=204)

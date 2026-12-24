"""Accès aux objets partagés de l'application (créés au démarrage dans web/app.py),
sous forme de dépendances FastAPI : les tests peuvent les remplacer."""

from __future__ import annotations

from fastapi import Request

import auth
from core import config
from core.attendance import local_tz
from core.engine import FaceEngine
from database.crud import Repository
from services.audit import AuditLog
from services.dashboard import DashboardService
from services.enrollment import EnrollmentService
from services.people import PeopleService

TZ = local_tz(config.TIMEZONE)


def get_engine(request: Request) -> FaceEngine:
    return request.app.state.engine


def get_repo(request: Request) -> Repository:
    return request.app.state.repo


def get_dashboard(request: Request) -> DashboardService:
    return DashboardService(get_engine(request).store, get_repo(request), TZ)


def get_people(request: Request) -> PeopleService:
    return PeopleService(get_engine(request), get_repo(request))


def get_enrollment(request: Request) -> EnrollmentService:
    return EnrollmentService(get_engine(request), get_repo(request))


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def get_audit(request: Request) -> AuditLog:
    """Journal d'audit au nom de la session courante (rôle lu au moment de l'écriture)."""
    role = auth.session_role(request)
    return AuditLog(get_engine(request).store, role.value if role else "?", client_ip(request))

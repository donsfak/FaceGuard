"""
Authentification de l'opérateur (avant : aucune, n'importe qui sur le réseau
pouvait enrôler, supprimer une personne ou lire les pointages).

Principe, volontairement simple pour un poste de contrôle :
  - deux rôles, chacun avec son mot de passe :
      * admin   (FACEGUARD_ADMIN_PASSWORD)  : tout, y compris enrôler, renommer, retirer ;
      * lecteur (FACEGUARD_VIEWER_PASSWORD, facultatif) : tableau de bord, liste des
        personnes et scanner — le poste de pointage, sans toucher à la base ;
  - après connexion, une session signée dans un cookie HttpOnly, SameSite=Strict ;
  - toute l'API (/api/*) exige la session, sauf /api/session (connexion) ; les
    fichiers de l'interface React et /health sont publics (ils ne contiennent aucune donnée) ;
  - protection CSRF : toute requête qui modifie quelque chose (POST...) doit
    venir de ce site (en-tête Origin ou Referer), en plus du SameSite=Strict ;
  - le WebSocket vérifie la session ET l'origine (sinon un autre site ouvert
    dans le navigateur pourrait se connecter au flux de reconnaissance).
"""

from __future__ import annotations

import hmac
import os
import secrets
import threading
import time
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import HTTPConnection

# Même .env que la base de données (web/.env), quel que soit le dossier de lancement.
load_dotenv(Path(__file__).resolve().parent / ".env")

SESSION_KEY = "operator"
PROTECTED_PREFIX = "/api/"
PUBLIC_PATHS = {"/api/session"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Limitation des essais de mot de passe : 5 échecs par adresse IP et par 5 minutes.
MAX_FAILURES = 5
FAILURE_WINDOW_S = 300


class Role(str, Enum):
    ADMIN = "admin"
    VIEWER = "viewer"


def _load_password() -> str:
    password = os.getenv("FACEGUARD_ADMIN_PASSWORD", "")
    if password:
        return password
    # Pas de mot de passe configuré : on en génère un pour cette exécution
    # plutôt que de laisser la plateforme ouverte (même principe que Jupyter).
    password = secrets.token_urlsafe(12)
    print(f"[AUTH] FACEGUARD_ADMIN_PASSWORD absent de web/.env -> mot de passe temporaire : {password}")
    return password


ADMIN_PASSWORD = _load_password()
# Facultatif : sans lui, seul l'administrateur peut se connecter.
VIEWER_PASSWORD = os.getenv("FACEGUARD_VIEWER_PASSWORD", "")
if VIEWER_PASSWORD and VIEWER_PASSWORD == ADMIN_PASSWORD:
    print("[AUTH] FACEGUARD_VIEWER_PASSWORD identique au mot de passe admin : compte lecteur désactivé.")
    VIEWER_PASSWORD = ""
# Sans clé fixe, les sessions sont simplement invalidées à chaque redémarrage.
SECRET_KEY = os.getenv("FACEGUARD_SECRET_KEY") or secrets.token_urlsafe(32)
# À activer derrière HTTPS (production) : le cookie n'est alors jamais envoyé en clair.
SECURE_COOKIES = os.getenv("FACEGUARD_SECURE_COOKIES", "0") == "1"


class LoginThrottle:
    def __init__(self, max_failures: int = MAX_FAILURES, window_s: float = FAILURE_WINDOW_S):
        self.max_failures = max_failures
        self.window_s = window_s
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, ip: str, now: float) -> list[float]:
        recent = [t for t in self._failures.get(ip, []) if now - t < self.window_s]
        self._failures[ip] = recent
        return recent

    def blocked(self, ip: str) -> bool:
        with self._lock:
            return len(self._recent(ip, time.time())) >= self.max_failures

    def record_failure(self, ip: str):
        with self._lock:
            now = time.time()
            self._recent(ip, now).append(now)

    def reset(self, ip: str):
        with self._lock:
            self._failures.pop(ip, None)


throttle = LoginThrottle()


def check_password(candidate: str) -> Role | None:
    """Rôle correspondant au mot de passe, ou None. compare_digest : temps constant,
    ne révèle pas combien de caractères sont justes ; les deux comparaisons sont
    toujours faites (le temps de réponse ne dit pas lequel a échoué)."""
    candidate_b = candidate.encode()
    is_admin = hmac.compare_digest(candidate_b, ADMIN_PASSWORD.encode())
    is_viewer = bool(VIEWER_PASSWORD) and hmac.compare_digest(candidate_b, VIEWER_PASSWORD.encode())
    return Role.ADMIN if is_admin else Role.VIEWER if is_viewer else None


def session_role(conn: HTTPConnection) -> Role | None:
    value = conn.session.get(SESSION_KEY)
    if value is True:            # session ouverte avant l'arrivée des rôles : c'était l'admin
        return Role.ADMIN
    try:
        return Role(value) if value else None
    except ValueError:
        return None


def is_authenticated(conn: HTTPConnection) -> bool:
    return session_role(conn) is not None


def open_session(request: Request, role: Role):
    request.session.clear()
    request.session[SESSION_KEY] = role.value


def require_admin(request: Request) -> None:
    """Dépendance FastAPI des routes qui modifient la base (enrôler, renommer, retirer)."""
    if session_role(request) is not Role.ADMIN:
        raise HTTPException(status_code=403, detail="Action réservée à l'administrateur.")


def same_origin(conn: HTTPConnection) -> bool:
    """La requête vient-elle d'une page de ce site ? (Origin, sinon Referer)"""
    source = conn.headers.get("origin") or conn.headers.get("referer")
    if not source:
        return False
    return urlsplit(source).netloc == conn.headers.get("host")


class AuthMiddleware(BaseHTTPMiddleware):
    """Requêtes HTTP uniquement : le WebSocket est vérifié dans son endpoint."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if request.method in UNSAFE_METHODS and not same_origin(request):
            return JSONResponse({"detail": "Requête refusée (origine inconnue)."}, status_code=403)
        if not path.startswith(PROTECTED_PREFIX) or path in PUBLIC_PATHS or is_authenticated(request):
            return await call_next(request)
        return JSONResponse({"detail": "Authentification requise."}, status_code=401)

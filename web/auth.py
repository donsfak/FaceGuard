"""
Authentification de l'opérateur (avant : aucune, n'importe qui sur le réseau
pouvait enrôler, supprimer une personne ou lire les pointages).

Principe, volontairement simple pour un poste de contrôle :
  - un mot de passe opérateur (variable FACEGUARD_ADMIN_PASSWORD) ;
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
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import Request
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


def check_password(candidate: str) -> bool:
    # compare_digest : temps constant, ne révèle pas combien de caractères sont justes.
    return hmac.compare_digest(candidate.encode(), ADMIN_PASSWORD.encode())


def is_authenticated(conn: HTTPConnection) -> bool:
    return bool(conn.session.get(SESSION_KEY))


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

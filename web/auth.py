"""
Authentification de l'opérateur (avant : aucune, n'importe qui sur le réseau
pouvait enrôler, supprimer une personne ou lire les pointages).

Principe, volontairement simple pour un poste de contrôle :
  - deux rôles, chacun avec son mot de passe :
      * admin   (FACEGUARD_ADMIN_PASSWORD)  : tout, y compris enrôler, renommer, retirer ;
      * lecteur (FACEGUARD_VIEWER_PASSWORD, facultatif) : tableau de bord, liste des
        personnes et scanner — le poste de pointage, sans toucher à la base ;
  - mots de passe d'au moins 12 caractères (sinon ignorés, voir _load_password) ;
  - après connexion, une session signée dans un cookie HttpOnly, SameSite=Strict,
    ET enregistrée côté serveur : la déconnexion la révoque vraiment (un cookie
    copié avant ne sert plus à rien) ; un redémarrage du serveur les révoque toutes ;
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
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import HTTPConnection

# Même .env que la base de données, quel que soit le dossier de lancement : web/.env,
# ou le fichier indiqué par FACEGUARD_ENV_FILE (secrets rangés hors du dépôt).
ENV_FILE = Path(os.getenv("FACEGUARD_ENV_FILE") or Path(__file__).resolve().parent / ".env")
load_dotenv(ENV_FILE)

SESSION_KEY = "operator"
SESSION_ID_KEY = "sid"
SESSION_MAX_AGE_S = 12 * 3600
MIN_PASSWORD_LENGTH = 12
PROTECTED_PREFIX = "/api/"
PUBLIC_PATHS = {"/api/session"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Limitation des essais de mot de passe : 5 échecs par adresse IP et par 5 minutes.
MAX_FAILURES = 5
FAILURE_WINDOW_S = 300
# Tentatives refusées pendant le blocage : au plus une ligne d'audit par adresse et par
# minute (un robot qui insiste ne remplit pas le journal, mais il y reste visible).
BLOCKED_REPORT_INTERVAL_S = 60


class Role(StrEnum):
    ADMIN = "admin"
    VIEWER = "viewer"


def _load_password() -> str:
    password = os.getenv("FACEGUARD_ADMIN_PASSWORD", "")
    if len(password) >= MIN_PASSWORD_LENGTH:
        return password
    # Mot de passe absent ou trop court : on en génère un pour cette exécution
    # plutôt que de laisser la plateforme ouverte (même principe que Jupyter).
    reason = "absent de web/.env" if not password else f"trop court (moins de {MIN_PASSWORD_LENGTH} caractères)"
    password = secrets.token_urlsafe(12)
    print(f"[AUTH] FACEGUARD_ADMIN_PASSWORD {reason} -> mot de passe temporaire : {password}")
    return password


def _load_viewer_password(admin_password: str) -> str:
    """Facultatif : sans lui, seul l'administrateur peut se connecter."""
    password = os.getenv("FACEGUARD_VIEWER_PASSWORD", "")
    if not password:
        return ""
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"[AUTH] FACEGUARD_VIEWER_PASSWORD trop court (moins de {MIN_PASSWORD_LENGTH} caractères) : "
              "compte lecteur désactivé.")
        return ""
    if password == admin_password:
        print("[AUTH] FACEGUARD_VIEWER_PASSWORD identique au mot de passe admin : compte lecteur désactivé.")
        return ""
    return password


ADMIN_PASSWORD = _load_password()
VIEWER_PASSWORD = _load_viewer_password(ADMIN_PASSWORD)
# Clé de signature du cookie. Sans clé fixe, une clé aléatoire est tirée à chaque
# démarrage (sans conséquence : un redémarrage ferme de toute façon les sessions).
SECRET_KEY = os.getenv("FACEGUARD_SECRET_KEY") or secrets.token_urlsafe(32)
# À activer derrière HTTPS (production) : le cookie n'est alors jamais envoyé en clair.
SECURE_COOKIES = os.getenv("FACEGUARD_SECURE_COOKIES", "0") == "1"


class SessionRegistry:
    """Sessions ouvertes, gardées en mémoire. Le cookie signé prouve seulement que le
    serveur l'a émis ; c'est ce registre qui dit si la session est encore valable
    (déconnexion = révocation immédiate, y compris pour un scanner déjà ouvert)."""

    def __init__(self, max_age_s: float = SESSION_MAX_AGE_S):
        self.max_age_s = max_age_s
        self._expiry: dict[str, float] = {}
        self._lock = threading.Lock()

    def open(self) -> str:
        sid = secrets.token_urlsafe(24)
        with self._lock:
            now = time.time()
            # Ménage des sessions expirées (jamais fermées par une déconnexion).
            self._expiry = {k: t for k, t in self._expiry.items() if t > now}
            self._expiry[sid] = now + self.max_age_s
        return sid

    def active(self, sid: object) -> bool:
        if not isinstance(sid, str):
            return False
        with self._lock:
            return self._expiry.get(sid, 0) > time.time()

    def revoke(self, sid: object):
        with self._lock:
            self._expiry.pop(sid, None)

    def clear(self):
        with self._lock:
            self._expiry.clear()


sessions = SessionRegistry()


class LoginThrottle:
    def __init__(self, max_failures: int = MAX_FAILURES, window_s: float = FAILURE_WINDOW_S):
        self.max_failures = max_failures
        self.window_s = window_s
        self._failures: dict[str, list[float]] = {}
        self._blocked_reported: dict[str, float] = {}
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
            if len(self._failures) > 10_000:
                # Beaucoup d'adresses différentes : on oublie celles sans échec récent
                # (sinon la mémoire grandirait sans limite).
                self._failures = {k: v for k, v in self._failures.items() if v and now - v[-1] < self.window_s}
            self._recent(ip, now).append(now)

    def should_report_blocked(self, ip: str, interval_s: float = BLOCKED_REPORT_INTERVAL_S) -> bool:
        """True pour la première tentative bloquée d'une adresse, puis au plus une fois
        par `interval_s` : c'est elle qui est écrite dans le journal d'audit."""
        with self._lock:
            now = time.time()
            if len(self._blocked_reported) > 10_000:
                self._blocked_reported = {k: t for k, t in self._blocked_reported.items() if now - t < interval_s}
            if now - self._blocked_reported.get(ip, float("-inf")) < interval_s:
                return False
            self._blocked_reported[ip] = now
            return True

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
    if not sessions.active(conn.session.get(SESSION_ID_KEY)):
        return None
    try:
        return Role(conn.session.get(SESSION_KEY))
    except ValueError:
        return None


def is_authenticated(conn: HTTPConnection) -> bool:
    return session_role(conn) is not None


def open_session(request: Request, role: Role):
    # Nouvel identifiant à chaque connexion : un identifiant connu d'avance ne sert à rien.
    close_session(request)
    request.session[SESSION_ID_KEY] = sessions.open()
    request.session[SESSION_KEY] = role.value


def close_session(request: Request):
    sessions.revoke(request.session.get(SESSION_ID_KEY))
    request.session.clear()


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

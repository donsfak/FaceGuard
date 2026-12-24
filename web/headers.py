"""
En-têtes de sécurité HTTP, ajoutés à toutes les réponses.

  - Content-Security-Policy : le navigateur n'exécute que les scripts servis par
    ce site (une injection de HTML ne peut pas lancer de JavaScript) et ne se
    connecte qu'à ce site (pas d'envoi d'images de la caméra ailleurs). Seules
    exceptions : les polices Google Fonts de l'interface ;
  - frame-ancestors 'none' / X-Frame-Options : la plateforme ne peut pas être
    affichée dans un cadre invisible d'un autre site (« clickjacking » : faire
    cliquer l'administrateur sur « Retirer » à son insu) ;
  - Permissions-Policy : la caméra pour ce site seulement, ni micro ni position ;
  - Cache-Control: no-store sur l'API : les pointages et les noms ne restent pas
    dans le cache du navigateur d'un poste partagé ;
  - Strict-Transport-Security seulement derrière HTTPS (FACEGUARD_SECURE_COOKIES=1).
"""

from __future__ import annotations

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

# React applique les attributs style={...} par le DOM : pas besoin de 'unsafe-inline'.
CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' https://fonts.googleapis.com",
    "font-src https://fonts.gstatic.com",
    "img-src 'self' data: blob:",       # icône (data:), aperçus des photos d'enrôlement (blob:)
    "media-src 'self' blob:",
    "connect-src 'self'",               # API et WebSocket (ws/wss du même site)
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])

COMMON_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    # same-origin : l'en-tête Referer reste envoyé à ce site (contrôle CSRF de auth.py),
    # jamais aux autres.
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}

# Pages de documentation de l'API (FACEGUARD_API_DOCS=1) : elles chargent leurs
# scripts depuis un CDN, la CSP de l'interface les bloquerait.
DOCS_PATHS = {"/docs", "/redoc", "/docs/oauth2-redirect"}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, hsts: bool = False):
        super().__init__(app)
        self.hsts = hsts

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        for name, value in COMMON_HEADERS.items():
            if name == "Content-Security-Policy" and path in DOCS_PATHS:
                continue
            response.headers.setdefault(name, value)
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if self.hsts:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        return response

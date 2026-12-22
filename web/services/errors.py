"""Erreurs métier, traduites en réponses HTTP par web/app.py (gestionnaire unique)."""

from __future__ import annotations


class ServiceError(Exception):
    """Refus métier. `detail` : texte, ou {message, rejected} pour l'enrôlement."""

    status_code = 400

    def __init__(self, detail: str | dict):
        super().__init__(detail if isinstance(detail, str) else detail.get("message", ""))
        self.detail = detail


class InvalidInput(ServiceError):
    status_code = 400


class NotFound(ServiceError):
    status_code = 404


class Conflict(ServiceError):
    status_code = 409

"""Journal d'audit : qui (rôle de la session, adresse IP) a fait quoi et quand.
Enregistré dans la base locale (table audit_log), consultable par l'admin
(GET /api/audit), effacé après config.AUDIT_RETENTION_DAYS jours."""

from __future__ import annotations

from core.store import LocalStore


class AuditLog:
    def __init__(self, store: LocalStore, actor: str, ip: str | None):
        self.store, self.actor, self.ip = store, actor, ip

    def log(self, action: str, target_id: str | None = None, detail: str = "") -> None:
        try:
            self.store.add_audit(self.actor, action, ip=self.ip, target_id=target_id, detail=detail)
        except Exception as exc:
            # L'action a déjà eu lieu : un journal indisponible ne doit pas la faire
            # passer pour un échec auprès de l'utilisateur.
            print(f"[AUDIT] Échec d'écriture ({action} {target_id or ''}) : {exc}")

    def recent(self, limit: int = 200) -> list[dict]:
        return self.store.recent_audit(limit)

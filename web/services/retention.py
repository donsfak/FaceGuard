"""Durée de conservation des données personnelles (RGPD, principe de limitation) :
les pointages et le journal d'audit trop anciens sont effacés, au démarrage puis
une fois par jour. Durées dans core/config.py (0 = conservation sans limite)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from core import config
from core.store import LocalStore
from database.crud import Repository

PURGE_INTERVAL_S = 24 * 3600
# Après un échec côté Supabase (réseau coupé...), nouvel essai plus tôt.
RETRY_INTERVAL_S = 3600


class RetentionService:
    def __init__(self, store: LocalStore, repo: Repository,
                 attendance_days: float = config.ATTENDANCE_RETENTION_DAYS,
                 audit_days: float = config.AUDIT_RETENTION_DAYS):
        self.store, self.repo = store, repo
        self.attendance_days, self.audit_days = attendance_days, audit_days

    def purge(self, now: datetime | None = None) -> dict:
        """Une passe de nettoyage. Retourne ce qui a été effacé (pour les logs et les tests)."""
        now = now or datetime.now(timezone.utc)
        report = {"attendance": 0, "audit": 0, "supabase_ok": True}
        if self.attendance_days > 0:
            report["attendance"], report["supabase_ok"] = self.repo.purge_before(
                now - timedelta(days=self.attendance_days))
        if self.audit_days > 0:
            report["audit"] = self.store.purge_audit_before(now - timedelta(days=self.audit_days))
        return report

    def start(self) -> threading.Event:
        """Thread de fond : une passe tout de suite, puis toutes les 24 h.
        Retourne l'événement à positionner pour l'arrêter."""
        stop = threading.Event()

        def loop():
            delay = 0.0
            while not stop.wait(delay):
                try:
                    report = self.purge()
                except Exception as exc:     # ne jamais tuer le thread
                    print(f"[RGPD] Purge des données anciennes en échec : {exc}")
                    delay = RETRY_INTERVAL_S
                    continue
                if report["attendance"] or report["audit"]:
                    print(f"[RGPD] Durée de conservation : {report['attendance']} pointage(s) et "
                          f"{report['audit']} entrée(s) du journal d'audit effacés.")
                if not report["supabase_ok"]:
                    print("[RGPD] Purge Supabase en échec : nouvel essai dans 1 h.")
                delay = PURGE_INTERVAL_S if report["supabase_ok"] else RETRY_INTERVAL_S

        threading.Thread(target=loop, name="retention", daemon=True).start()
        return stop

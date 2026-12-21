"""Tableau de bord : journal des derniers pointages et statistiques de la journée."""

from __future__ import annotations

from datetime import tzinfo

from core.attendance import compute_stats, day_start_utc, is_suspicious
from core.store import LocalStore
from database.crud import Repository, supabase_status


class DashboardService:
    def __init__(self, store: LocalStore, repo: Repository, tz: tzinfo):
        self.store, self.repo, self.tz = store, repo, tz

    def with_current_names(self, logs: list[dict]) -> list[dict]:
        """Affiche le nom ACTUEL de chaque personne : un pointage fait avant un
        renommage suit la personne grâce à son identifiant."""
        names = {p.id: p.display_name for p in self.store.list_persons(active_only=False)}
        return [{**l, "user_name": names.get(l.get("person_id"), l.get("user_name"))} for l in logs]

    def payload(self, limit: int = 100) -> dict:
        # Le journal affiche les `limit` derniers pointages, mais les statistiques
        # portent sur TOUTE la journée (avant : sur ces `limit` lignes seulement).
        logs, source = self.repo.recent(limit)
        today = self.with_current_names(self.repo.since(day_start_utc(self.tz)))
        persons = self.store.list_persons()
        return {
            "source": source,
            "supabase_status": supabase_status(),
            "logs": self.with_current_names(logs),
            "stats": compute_stats(today, [p.display_name for p in persons]),
            # nom -> identifiant : le tableau de bord affiche la miniature des présents et absents
            "person_ids": {p.display_name: p.id for p in persons},
        }

    def last_seen(self, limit: int = 300) -> dict[str, str]:
        """Dernier passage vérifié de chaque personne (nom actuel -> horodatage)."""
        logs, _ = self.repo.recent(limit)
        seen: dict[str, str] = {}
        for l in self.with_current_names(logs):      # du plus récent au plus ancien
            n = l.get("user_name")
            if n and n not in seen and not is_suspicious(l.get("liveness_status")):
                seen[n] = l.get("timestamp")
        return seen

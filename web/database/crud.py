"""
Personnes et pointages côté plateforme web.

  - Base locale (core/store.py) : reçoit TOUJOURS le pointage en premier.
    Le scanner fonctionne donc même si Supabase ne répond pas.
  - Supabase (si configuré) : copie des personnes (identifiant + nom, aucune
    donnée biométrique) et des pointages, lue par le tableau de bord.
    Les pointages pas encore envoyés (synced = 0) sont renvoyés à la prochaine
    synchronisation : une coupure réseau ne perd rien.

Avant : chaque pointage était écrit dans un CSV ET dans Supabase, sans lien
entre les deux ni reprise en cas d'échec.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone

from core.store import LocalStore, Person
from database import client as db_client

SYNC_BATCH = 200
# Renvoi périodique des pointages en attente : sans lui, après une coupure de
# Supabase, ils ne repartaient qu'au pointage suivant (tableau de bord faux d'ici là).
SYNC_INTERVAL_S = 30
# Une ancienne base Supabase sans la table persons ni la colonne person_id
# (docs/supabase_setup.sql d'avant) reste utilisable : les pointages y sont
# envoyés sans identifiant de personne.
_LEGACY_HINT = ("schéma Supabase ancien (table persons ou colonne person_id absente) : "
                "exécutez docs/supabase_setup.sql — pointages envoyés sans identifiant en attendant")


def _explain(exc) -> str:
    msg = str(exc)
    if "42501" in msg or "row-level security" in msg:
        return ("écriture refusée par RLS : utilisez la clé service_role dans web/.env "
                "(voir docs/supabase_setup.sql)")
    if "does not exist" in msg or "PGRST205" in msg or "PGRST204" in msg:
        return "table ou colonne absente : exécutez docs/supabase_setup.sql dans Supabase"
    return f"erreur Supabase : {msg[:200]}"


def _is_schema_error(exc) -> bool:
    """Table ou colonne absente (ancien schéma). Une erreur RLS cite aussi la table
    (« ... policy for table "persons" ») : elle ne doit pas passer pour un ancien schéma."""
    msg = str(exc)
    if "42501" in msg or "row-level security" in msg:
        return False
    return any(k in msg for k in ("PGRST204", "PGRST205", "does not exist", "Could not find"))


def supabase_status() -> str:
    return db_client.STATUS


class Repository:
    def __init__(self, store: LocalStore, client=None):
        self.store = store
        self.client = client
        self.legacy_schema = False
        self._sync_lock = threading.Lock()

    # ------------------------------------------------------------ statut
    def _ok(self):
        db_client.STATUS = _LEGACY_HINT if self.legacy_schema else "ok"

    def _fail(self, exc):
        db_client.STATUS = _explain(exc)

    @property
    def source(self) -> str:
        return "Supabase" if self.client is not None else "Base locale"

    # --------------------------------------------------------- personnes
    def sync_person(self, person: Person) -> bool:
        """Crée ou met à jour la personne dans Supabase (après enrôlement ou renommage)."""
        return self._upsert_persons([person])

    def _upsert_persons(self, persons: list[Person]) -> bool:
        if self.client is None or self.legacy_schema or not persons:
            return self.client is not None
        rows = [{"id": p.id, "display_name": p.display_name, "created_at": p.created_at} for p in persons]
        try:
            self.client.table("persons").upsert(rows).execute()
        except Exception as exc:
            if _is_schema_error(exc):
                self.legacy_schema = True
                self._ok()
                return True
            self._fail(exc)
            return False
        return True

    def delete_person(self, person_id: str):
        """Supprime la personne dans Supabase ; ses pointages y restent, sans identifiant
        (contrainte « on delete set null »)."""
        if self.client is None or self.legacy_schema:
            return
        try:
            self.client.table("persons").delete().eq("id", person_id).execute()
        except Exception as exc:
            if not _is_schema_error(exc):
                self._fail(exc)

    # --------------------------------------------------------- pointages
    def purge_before(self, cutoff: datetime) -> tuple[int, bool]:
        """Durée de conservation : efface les pointages antérieurs à `cutoff`, en local
        puis dans Supabase. Retourne (nombre effacé en local, Supabase à jour ?)."""
        local = self.store.purge_attendance_before(cutoff)
        if self.client is None:
            return local, True
        try:
            (self.client.table("attendance_logs").delete()
             .lt("timestamp", cutoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")).execute())
        except Exception as exc:
            self._fail(exc)
            return local, False
        return local, True

    def record(self, user_name: str, liveness_status: str, confidence_score: float,
               person_id: str | None = None) -> dict:
        """Enregistre un pointage localement puis tente de l'envoyer à Supabase."""
        row = self.store.add_attendance(user_name, liveness_status, confidence_score, person_id=person_id)
        self.sync()
        return row

    def start_background_sync(self, interval_s: float = SYNC_INTERVAL_S) -> threading.Event:
        """Lance un thread qui appelle sync() toutes les `interval_s` secondes.
        Retourne l'événement à positionner pour l'arrêter."""
        stop = threading.Event()

        def loop():
            while not stop.wait(interval_s):
                try:
                    sent = self.sync()
                    if sent:
                        print(f"[DB] {sent} pointage(s) en attente envoyé(s) à Supabase.")
                except Exception as exc:  # ne jamais tuer le thread : on réessaiera
                    print(f"[DB] Synchronisation périodique en échec : {exc}")

        if self.client is not None:
            threading.Thread(target=loop, name="supabase-sync", daemon=True).start()
        return stop

    def sync(self) -> int:
        """Envoie à Supabase les pointages locaux pas encore synchronisés.
        Retourne le nombre envoyé. Un seul envoi à la fois (pas de doublon)."""
        if self.client is None or not self._sync_lock.acquire(blocking=False):
            return 0
        try:
            sent = 0
            while rows := self.store.unsynced_attendance(SYNC_BATCH):
                if not self._send(rows):
                    break
                self.store.mark_synced(r["id"] for r in rows)
                sent += len(rows)
            return sent
        finally:
            self._sync_lock.release()

    def _send(self, rows: list[dict]) -> bool:
        person_ids = {r["person_id"] for r in rows if r["person_id"]}
        persons = [p for p in (self.store.get_person(pid) for pid in person_ids) if p]
        if not self._upsert_persons(persons):
            return False
        keys = ["timestamp", "user_name", "liveness_status", "confidence_score"]
        if not self.legacy_schema:
            keys.append("person_id")
        payload = [{k: r[k] for k in keys} for r in rows]
        try:
            self.client.table("attendance_logs").insert(payload).execute()
        except Exception as exc:
            if not self.legacy_schema and _is_schema_error(exc):
                self.legacy_schema = True
                return self._send(rows)
            self._fail(exc)
            return False
        self._ok()
        return True

    def recent(self, limit: int = 100) -> tuple[list[dict], str]:
        """Derniers pointages (du plus récent au plus ancien) et leur origine."""
        if self.client is not None:
            try:
                data = (self.client.table("attendance_logs").select("*")
                        .order("timestamp", desc=True).limit(limit).execute().data)
                self._ok()
                return data, "Supabase"
            except Exception as exc:
                self._fail(exc)
        return self.store.recent_attendance(limit), "Base locale"

    def since(self, start: datetime, limit: int = 5000) -> list[dict]:
        if self.client is not None:
            try:
                data = (self.client.table("attendance_logs").select("*")
                        .gte("timestamp", start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
                        .order("timestamp", desc=True).limit(limit).execute().data)
                self._ok()
                return data
            except Exception as exc:
                self._fail(exc)
        return self.store.attendance_since(start, limit)

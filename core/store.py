"""
Stockage local (SQLite) : la source de vérité de la reconnaissance.

Pourquoi SQLite plutôt que le fichier .npz d'avant ?
  - chaque personne a un identifiant stable (UUID) : on peut la renommer sans
    perdre ses embeddings ni l'historique de ses pointages ;
  - ajout, suppression et renommage sont des transactions : un enrôlement
    interrompu ne laisse jamais une base à moitié écrite ;
  - deux enrôlements simultanés du même nom ne créent pas deux personnes
    (contrainte UNIQUE sur le nom normalisé : « Élodie » = « élodie »).

Les embeddings (données biométriques, RGPD art. 9) restent sur cette machine :
seuls les noms et les pointages sont envoyés à Supabase (web/database/).

Tables :
  persons     id, display_name, created_at, thumbnail (miniature JPEG du visage ;
              b"" = aucun visage exploitable trouvé, pour ne pas rechercher à chaque affichage)
  embeddings  id, person_id -> persons, vector (512 float32), source, created_at
  attendance  pointages ; `synced` = 0 tant qu'ils n'ont pas été envoyés à
              Supabase (file d'attente en cas de coupure réseau)
  audit_log   actions de l'administrateur (enrôlement, renommage, retrait, connexions)

Protection du fichier : lisible par son seul propriétaire (0600, si le système de
fichiers le permet) et `secure_delete` : une personne retirée est vraiment effacée
du fichier (sans lui, SQLite laisse les octets supprimés dans les pages libres).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import sqlite3
import threading
import unicodedata
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

EMBEDDING_DIM = 512

SCHEMA = """
CREATE TABLE IF NOT EXISTS persons (
    id            TEXT PRIMARY KEY,
    display_name  TEXT NOT NULL,
    -- clé de comparaison : nom en minuscules Unicode (COLLATE NOCASE de SQLite
    -- ne traite que l'ASCII et distinguerait « Élodie » de « élodie »)
    name_key      TEXT NOT NULL UNIQUE,
    created_at    TEXT NOT NULL,
    thumbnail     BLOB
);
CREATE TABLE IF NOT EXISTS embeddings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id   TEXT NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    vector      BLOB NOT NULL,
    source      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS embeddings_person_idx ON embeddings(person_id);
CREATE TABLE IF NOT EXISTS attendance (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp         TEXT NOT NULL,
    person_id         TEXT REFERENCES persons(id) ON DELETE SET NULL,
    user_name         TEXT NOT NULL,
    liveness_status   TEXT,
    confidence_score  REAL,
    synced            INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS attendance_timestamp_idx ON attendance(timestamp);
CREATE TABLE IF NOT EXISTS meta (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS attendance_unsynced_idx ON attendance(synced) WHERE synced = 0;
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp  TEXT NOT NULL,
    actor      TEXT NOT NULL,      -- rôle de la session (admin, viewer) ou « ? »
    ip         TEXT,
    action     TEXT NOT NULL,      -- login, login_failed, login_blocked, logout, enroll, rename, delete
    target_id  TEXT,               -- identifiant de la personne concernée
    detail     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS audit_log_timestamp_idx ON audit_log(timestamp);
"""


@dataclass(frozen=True)
class Person:
    id: str
    display_name: str
    created_at: str
    embeddings: int = 0
    has_thumbnail: bool = False


class NameTaken(ValueError):
    """Le nom est déjà porté par une autre personne."""


def name_key(name: str) -> str:
    """Forme de comparaison d'un nom : NFC + casefold (« Élodie » == « ÉLODIE »)."""
    return unicodedata.normalize("NFC", name).casefold()


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _utc_iso(moment: datetime) -> str:
    """Même format que les horodatages enregistrés (comparaison de chaînes fiable)."""
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _to_blob(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype=np.float32).reshape(EMBEDDING_DIM).tobytes()


class LocalStore:
    """Accès à la base locale. Une seule connexion, protégée par un verrou :
    le serveur web l'utilise depuis plusieurs threads."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None : on gère les transactions nous-mêmes (BEGIN ... COMMIT).
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            self._conn.execute("PRAGMA secure_delete = ON")
            self._conn.executescript(SCHEMA)
        if str(path) != ":memory:":
            # Sans effet (et sans erreur) sur un système de fichiers sans droits Unix (NTFS, FAT...).
            with contextlib.suppress(OSError):
                os.chmod(self.path, 0o600)

    # ------------------------------------------------------------- outils
    def _transaction(self):
        store = self

        class _Tx:
            def __enter__(self):
                store._lock.acquire()
                store._conn.execute("BEGIN IMMEDIATE")
                return store._conn

            def __exit__(self, exc_type, exc, tb):
                try:
                    store._conn.execute("ROLLBACK" if exc_type else "COMMIT")
                finally:
                    store._lock.release()
                return False

        return _Tx()

    def _query(self, sql: str, params: Iterable = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def close(self):
        with self._lock:
            self._conn.close()

    def backup(self, destination: Path | str):
        """Copie cohérente de la base (API de sauvegarde SQLite), même en cours d'utilisation."""
        destination = Path(destination)
        with self._lock, sqlite3.connect(str(destination)) as dst:
            self._conn.backup(dst)

    # ------------------------------------------------------------ personnes
    def _person(self, row) -> Person:
        """Ligne issue de _PERSON_SELECT -> Person."""
        return Person(row["id"], row["display_name"], row["created_at"], row["n"], bool(row["has_thumb"]))

    _PERSON_SELECT = """
        SELECT p.id, p.display_name, p.created_at, length(p.thumbnail) > 0 AS has_thumb,
               (SELECT COUNT(*) FROM embeddings e WHERE e.person_id = p.id) AS n
        FROM persons p
    """

    def get_person(self, person_id: str) -> Person | None:
        rows = self._query(self._PERSON_SELECT + " WHERE p.id = ?", (person_id,))
        return self._person(rows[0]) if rows else None

    def find_by_name(self, name: str) -> Person | None:
        """Recherche insensible à la casse ('falibeta' trouve 'Falibeta')."""
        rows = self._query(self._PERSON_SELECT + " WHERE p.name_key = ?", (name_key(name),))
        return self._person(rows[0]) if rows else None

    def list_persons(self, active_only: bool = True) -> list[Person]:
        """Personnes triées par nom ; `active_only` : seulement celles qui ont des embeddings
        (une personne sans embedding ne peut pas être reconnue)."""
        rows = self._query(self._PERSON_SELECT + " ORDER BY p.name_key")
        persons = [self._person(r) for r in rows]
        return [p for p in persons if p.embeddings > 0] if active_only else persons

    def _get_or_create(self, conn, name: str) -> str:
        row = conn.execute("SELECT id FROM persons WHERE name_key = ?", (name_key(name),)).fetchone()
        if row:
            return row["id"]
        person_id = str(uuid.uuid4())
        conn.execute("INSERT INTO persons (id, display_name, name_key, created_at) VALUES (?, ?, ?, ?)",
                     (person_id, name, name_key(name), utc_now()))
        return person_id

    def add_embeddings(self, name: str, vectors: Iterable[np.ndarray], source: str) -> Person:
        """Ajoute des embeddings à la personne `name` (créée si besoin), en une transaction."""
        now = utc_now()
        with self._transaction() as conn:
            person_id = self._get_or_create(conn, name)
            conn.executemany(
                "INSERT INTO embeddings (person_id, vector, source, created_at) VALUES (?, ?, ?, ?)",
                [(person_id, _to_blob(v), source, now) for v in vectors],
            )
            # De nouvelles photos : une miniature introuvable jusqu'ici peut maintenant exister.
            conn.execute("UPDATE persons SET thumbnail = NULL WHERE id = ? AND thumbnail = x''", (person_id,))
        return self.get_person(person_id)

    def rename_person(self, person_id: str, new_name: str) -> Person:
        with self._transaction() as conn:
            other = conn.execute("SELECT id FROM persons WHERE name_key = ?", (name_key(new_name),)).fetchone()
            if other and other["id"] != person_id:
                raise NameTaken(new_name)
            conn.execute("UPDATE persons SET display_name = ?, name_key = ? WHERE id = ?",
                         (new_name, name_key(new_name), person_id))
        return self.get_person(person_id)

    def delete_person(self, person_id: str) -> int:
        """Supprime la personne et (en cascade) ses embeddings. Ses pointages locaux
        sont gardés, détachés de la personne. Retourne le nombre d'embeddings supprimés."""
        with self._transaction() as conn:
            n = conn.execute("SELECT COUNT(*) FROM embeddings WHERE person_id = ?", (person_id,)).fetchone()[0]
            deleted = conn.execute("DELETE FROM persons WHERE id = ?", (person_id,)).rowcount
        return n if deleted else 0

    def set_thumbnail(self, person_id: str, jpeg: bytes | None):
        with self._lock:
            self._conn.execute("UPDATE persons SET thumbnail = ? WHERE id = ?", (jpeg, person_id))

    def get_thumbnail(self, person_id: str) -> bytes | None:
        rows = self._query("SELECT thumbnail FROM persons WHERE id = ?", (person_id,))
        return rows[0]["thumbnail"] if rows else None

    # ----------------------------------------------------------- embeddings
    def load_gallery(self) -> tuple[np.ndarray, list[str], list[str]]:
        """Tous les embeddings -> (vecteurs N x 512, person_id par vecteur, nom par vecteur)."""
        rows = self._query("""SELECT e.vector, p.id, p.display_name FROM embeddings e
                              JOIN persons p ON p.id = e.person_id ORDER BY e.id""")
        if not rows:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32), [], []
        vectors = np.frombuffer(b"".join(r["vector"] for r in rows), dtype=np.float32).reshape(-1, EMBEDDING_DIM)
        return vectors.copy(), [r["id"] for r in rows], [r["display_name"] for r in rows]

    def person_vectors(self, person_id: str) -> np.ndarray:
        rows = self._query("SELECT vector FROM embeddings WHERE person_id = ?", (person_id,))
        if not rows:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        return np.frombuffer(b"".join(r["vector"] for r in rows), dtype=np.float32).reshape(-1, EMBEDDING_DIM).copy()

    def replace_all_embeddings(self, names: list[str], vectors: np.ndarray, source: str):
        """Ré-encodage complet du dataset (src/02_encode_faces.py) : la galerie devient
        exactement le dataset. Les personnes existantes gardent leur identifiant
        (donc leurs pointages) ; celles absentes du dataset n'ont plus d'embedding."""
        now = utc_now()
        with self._transaction() as conn:
            conn.execute("DELETE FROM embeddings")
            conn.execute("UPDATE persons SET thumbnail = NULL")
            ids = {}
            for name in dict.fromkeys(names):
                ids[name] = self._get_or_create(conn, name)
            conn.executemany(
                "INSERT INTO embeddings (person_id, vector, source, created_at) VALUES (?, ?, ?, ?)",
                [(ids[n], _to_blob(v), source, now) for n, v in zip(names, vectors, strict=True)],
            )

    def is_empty(self) -> bool:
        return not self._query("SELECT 1 FROM persons LIMIT 1")

    def is_pristine(self) -> bool:
        """Base jamais utilisée : ni personne, ni pointage. Une base vidée par
        l'opérateur (toutes les personnes retirées) n'est PAS neuve."""
        return self.is_empty() and not self._query("SELECT 1 FROM attendance LIMIT 1")

    def get_meta(self, key: str) -> str | None:
        rows = self._query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_meta(self, key: str, value: str):
        with self._lock:
            self._conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) "
                               "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    # ------------------------------------------------------------ pointages
    def add_attendance(self, user_name: str, liveness_status: str, confidence_score: float,
                       person_id: str | None = None, timestamp: str | None = None, synced: bool = False) -> dict:
        row = {
            "timestamp": timestamp or utc_now(),
            "person_id": person_id,
            "user_name": user_name,
            "liveness_status": liveness_status,
            "confidence_score": round(float(confidence_score), 4),
        }
        with self._lock:
            # La personne a pu être supprimée entre la reconnaissance et l'écriture.
            if person_id and not self._conn.execute("SELECT 1 FROM persons WHERE id = ?", (person_id,)).fetchone():
                row["person_id"] = None
            cur = self._conn.execute(
                """INSERT INTO attendance (timestamp, person_id, user_name, liveness_status, confidence_score, synced)
                   VALUES (:timestamp, :person_id, :user_name, :liveness_status, :confidence_score, :synced)""",
                {**row, "synced": int(synced)},
            )
        return {"id": cur.lastrowid, **row}

    def mark_synced(self, ids: Iterable[int]):
        ids = list(ids)
        if ids:
            with self._lock:
                self._conn.execute(f"UPDATE attendance SET synced = 1 WHERE id IN ({','.join('?' * len(ids))})", ids)

    def unsynced_attendance(self, limit: int = 500) -> list[dict]:
        rows = self._query("SELECT * FROM attendance WHERE synced = 0 ORDER BY id LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def recent_attendance(self, limit: int = 100) -> list[dict]:
        rows = self._query("SELECT * FROM attendance ORDER BY timestamp DESC, id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def attendance_since(self, start: datetime, limit: int = 5000) -> list[dict]:
        rows = self._query("SELECT * FROM attendance WHERE timestamp >= ? ORDER BY timestamp DESC, id DESC LIMIT ?",
                           (_utc_iso(start), limit))
        return [dict(r) for r in rows]

    def purge_attendance_before(self, cutoff: datetime) -> int:
        """Efface les pointages antérieurs à `cutoff` (envoyés à Supabase ou non :
        passé la durée de conservation, ils n'ont plus à exister nulle part)."""
        with self._lock:
            return self._conn.execute("DELETE FROM attendance WHERE timestamp < ?", (_utc_iso(cutoff),)).rowcount

    # ------------------------------------------------------ journal d'audit
    def add_audit(self, actor: str, action: str, ip: str | None = None, target_id: str | None = None,
                  detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log (timestamp, actor, ip, action, target_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (utc_now(), actor, ip, action, target_id, detail))

    def recent_audit(self, limit: int = 200) -> list[dict]:
        rows = self._query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def purge_audit_before(self, cutoff: datetime) -> int:
        with self._lock:
            return self._conn.execute("DELETE FROM audit_log WHERE timestamp < ?", (_utc_iso(cutoff),)).rowcount


def backup_before_rebuild(store: LocalStore) -> Path | None:
    """Sauvegarde models/faceguard.sqlite3 -> .bak avant un ré-encodage complet."""
    if not store.path.exists() or str(store.path) == ":memory:":
        return None
    backup = store.path.with_suffix(store.path.suffix + ".bak")
    tmp = backup.with_suffix(backup.suffix + ".tmp")
    store.backup(tmp)
    # Même protection que la base : la copie contient aussi les embeddings (biométrie).
    with contextlib.suppress(OSError):
        os.chmod(tmp, 0o600)
    shutil.move(str(tmp), str(backup))
    return backup

"""
Import des anciennes données dans la base locale SQLite (core/store.py) :
  - models/encodings_arcface.npz  -> personnes + embeddings ;
  - docs/recognition_log.csv      -> pointages (marqués déjà synchronisés :
    ceux qui devaient aller dans Supabase y sont déjà).

Lancé automatiquement au démarrage de la plateforme sur une base NEUVE (jamais
utilisée), une seule fois, ou à la main : python scripts/migrer_base_locale.py
Les fichiers d'origine ne sont ni modifiés ni supprimés.
"""

from __future__ import annotations

import csv
from datetime import timezone
from pathlib import Path

import numpy as np

from core.attendance import parse_timestamp
from core.store import LocalStore


def to_utc_iso(value) -> str | None:
    """Horodatage ISO 8601 -> UTC « 2026-09-30T10:23:55+00:00 », le format de la base
    locale (les comparaisons de dates y sont des comparaisons de chaînes)."""
    dt = parse_timestamp(value)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds") if dt else None


def import_npz(store: LocalStore, npz_path: Path) -> dict[str, int]:
    """Retourne {nom: embeddings importés}. Deux orthographes d'un même nom
    ('Falibeta' / 'falibeta') deviennent une seule personne."""
    with np.load(npz_path, allow_pickle=False) as data:
        encodings = data["encodings"].astype(np.float32)
        names = [str(n) for n in data["names"].tolist()]
    by_name: dict[str, list] = {}
    for name, vec in zip(names, encodings, strict=True):
        by_name.setdefault(name, []).append(vec / np.linalg.norm(vec))
    imported = {}
    for name, vectors in by_name.items():
        person = store.add_embeddings(name, vectors, source="npz")
        imported[person.display_name] = imported.get(person.display_name, 0) + len(vectors)
    return imported


def import_csv_logs(store: LocalStore, csv_path: Path) -> int:
    count = 0
    with open(csv_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            ts, name = to_utc_iso(row.get("timestamp")), row.get("user_name")
            if not ts or not name:
                continue   # ancien format dlib (timestamp,nom,distance) : ignoré
            person = store.find_by_name(name)
            try:
                score = float(row.get("confidence_score") or 0)
            except ValueError:
                score = 0.0
            store.add_attendance(name, row.get("liveness_status") or "", score,
                                 person_id=person.id if person else None, timestamp=ts, synced=True)
            count += 1
    return count


MIGRATED_KEY = "migrated_from_npz"


def migrate_if_needed(store: LocalStore, npz_path: Path, csv_path: Path) -> bool:
    """Import unique, sur une base neuve seulement. Avant, la condition était « aucune
    personne » : après que l'opérateur avait retiré tout le monde, le redémarrage
    suivant réimportait silencieusement les personnes de l'ancien .npz."""
    if store.get_meta(MIGRATED_KEY) or not store.is_pristine() or not npz_path.exists():
        return False
    imported = import_npz(store, npz_path)
    logs = import_csv_logs(store, csv_path) if csv_path.exists() else 0
    store.set_meta(MIGRATED_KEY, npz_path.name)
    print(f"[MIGRATION] {npz_path.name} -> {store.path.name} : {len(imported)} personnes, "
          f"{sum(imported.values())} embeddings, {logs} pointages importés.")
    return True

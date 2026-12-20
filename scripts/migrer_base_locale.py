"""
Importe models/encodings_arcface.npz et docs/recognition_log.csv dans la base
locale models/faceguard.sqlite3 (fait aussi automatiquement au démarrage de la
plateforme si la base est vide).

Usage :
    python scripts/migrer_base_locale.py
    python scripts/migrer_base_locale.py --npz autre.npz --csv autre.csv
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config  # noqa: E402
from core.migration import migrate_if_needed  # noqa: E402
from core.store import LocalStore  # noqa: E402


def main():
    p = argparse.ArgumentParser(description="Migration .npz/.csv -> base locale SQLite")
    p.add_argument("--npz", type=Path, default=config.ENCODINGS_PATH)
    p.add_argument("--csv", type=Path, default=config.RECOGNITION_LOG)
    p.add_argument("--db", type=Path, default=config.LOCAL_DB_PATH)
    args = p.parse_args()
    if not args.npz.exists():
        sys.exit(f"[ERREUR] {args.npz} introuvable.")
    store = LocalStore(args.db)
    if not migrate_if_needed(store, args.npz, args.csv):
        sys.exit(f"[INFO] {args.db} contient déjà des personnes : rien à importer.")
    for person in store.list_persons():
        print(f"  - {person.display_name:<15} {person.embeddings:>3} embeddings  ({person.id})")


if __name__ == "__main__":
    main()

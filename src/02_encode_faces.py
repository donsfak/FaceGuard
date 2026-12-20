"""
Étape 2 — Encodage du dataset avec InsightFace (SCRFD + ArcFace).

Parcourt dataset/<personne>/*.jpg, extrait un embedding 512-D par photo et
remplace la galerie de la base locale models/faceguard.sqlite3 (une copie
.bak est faite avant). Les personnes déjà connues gardent leur identifiant,
donc leur historique de pointages.

Qualité des données : si une photo contient plusieurs visages, on garde celui
qui ressemble aux autres photos de la personne (et pas forcément le plus grand).
Les photos inexploitables sont listées à la fin : à revoir ou à reprendre.

Usage (depuis n'importe quel dossier) :
    python src/02_encode_faces.py
    python src/02_encode_faces.py --det-size 320 --gpu
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config  # noqa: E402
from core.engine import FaceEngine, encode_dataset  # noqa: E402
from core.store import LocalStore, backup_before_rebuild  # noqa: E402


def parse_args():
    p = argparse.ArgumentParser(description="Encodage du dataset (InsightFace / ArcFace)")
    p.add_argument("--dataset", type=Path, default=config.DATASET_DIR)
    p.add_argument("--db", type=Path, default=config.LOCAL_DB_PATH)
    p.add_argument("--det-size", type=int, default=config.DET_SIZE)
    p.add_argument("--gpu", action="store_true")
    return p.parse_args()


def main():
    args = parse_args()
    if not args.dataset.is_dir():
        sys.exit(f"[ERREUR] Dossier dataset introuvable : {args.dataset}")

    engine = FaceEngine(det_size=args.det_size, gpu=args.gpu)

    t0 = time.perf_counter()
    encodings, names, report = encode_dataset(engine, args.dataset)
    if len(names) == 0:
        sys.exit("[ERREUR] Aucun visage encodé : base non modifiée.")

    store = LocalStore(args.db)
    backup = backup_before_rebuild(store)
    if backup:
        print(f"[INFO] Ancienne base sauvegardée : {backup}")
    store.replace_all_embeddings(names, encodings, source="dataset")

    print("\n[RÉSUMÉ]")
    for person in store.list_persons():
        flag = "  <- moins de 5 photos exploitables !" if person.embeddings < 5 else ""
        print(f"  - {person.display_name:<15} {person.embeddings:>3} embeddings{flag}")
    print(f"  Visages encodés   : {report['processed']}")
    print(f"  Photos ignorées   : {report['skipped']}")
    print(f"  Photos multi-visages : {report['multi_face_images']}")
    print(f"  Durée             : {time.perf_counter() - t0:.1f} s")
    print(f"  Base              : {args.db}")


if __name__ == "__main__":
    main()

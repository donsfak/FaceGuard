"""
Calibration du modèle de vivacité (liveness.onnx d'InsightFace) sur des photos.

Mesure, pour chaque dossier, la distribution du score « vrai visage » et la part
d'images refusées à différents seuils. Sert à choisir FACE_LIVENESS_LIVE et
FACE_LIVENESS_SPOOF (core/config.py), et à documenter le choix dans le rapport.

  --reels   dossiers de VRAIS visages (photos prises directement par la caméra)
  --fraudes dossiers de FRAUDES : photos d'une photo imprimée ou d'un écran,
            prises avec la caméra du poste (voir docs/protocole_tests.md)

Usage :
    python scripts/calibrer_vivacite.py
    python scripts/calibrer_vivacite.py --reels dataset --fraudes conditions/fraude
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from core import config  # noqa: E402
from core.engine import FaceEngine, largest_face, load_liveness_model  # noqa: E402

THRESHOLDS = (0.5, 0.8, 0.9, 0.95)


def scores_in(engine: FaceEngine, folder: Path) -> tuple[list[float], int]:
    scores, skipped = [], 0
    for path in sorted(p for p in folder.rglob("*") if p.suffix.lower() in config.IMAGE_EXTENSIONS):
        img = cv2.imread(str(path))
        face = largest_face(engine.detect(img)) if img is not None else None
        score = engine.live_score(img, face) if face is not None else None
        if score is None:
            skipped += 1
        else:
            scores.append(score)
    return scores, skipped


def report(title: str, scores: list[float], skipped: int, real: bool):
    s = np.array(scores)
    print(f"\n{title} : {len(s)} visages évalués, {skipped} ignorés (sans visage ou trop près du bord)")
    if not len(s):
        return
    print("  quantiles 1 / 5 / 25 / 50 % :", np.round(np.percentile(s, [1, 5, 25, 50]), 3))
    for t in THRESHOLDS:
        share = np.mean(s < t) * 100
        what = "vrais visages refusés" if real else "fraudes détectées"
        print(f"  seuil {t:<4} : {share:5.1f} % de {what} (sur une seule image)")


def main():
    p = argparse.ArgumentParser(description="Calibration du modèle de vivacité")
    p.add_argument("--reels", type=Path, nargs="*", default=[config.DATASET_DIR, config.TEST_DATASET_DIR])
    p.add_argument("--fraudes", type=Path, nargs="*", default=[config.ROOT_DIR / "conditions" / "fraude"])
    args = p.parse_args()

    liveness = load_liveness_model()
    if liveness is None:
        sys.exit("[ERREUR] Modèle de vivacité indisponible (InsightFace >= 2.2 requis).")
    engine = FaceEngine(liveness_model=liveness, det_size=config.DET_SIZE)

    for kind, folders in (("RÉELS", args.reels), ("FRAUDES", args.fraudes)):
        for folder in folders:
            if folder.is_dir():
                report(f"{kind} — {folder}", *scores_in(engine, folder), real=kind == "RÉELS")
            elif kind == "FRAUDES":
                print(f"\n(aucun dossier de fraudes : {folder} — voir docs/protocole_tests.md)")
    print(f"\nRéglage actuel : vivant si médiane des {config.LIVENESS_WINDOW} dernières images >= "
          f"{config.LIVENESS_LIVE_THRESHOLD}, fraude si < {config.LIVENESS_SPOOF_THRESHOLD}.")


if __name__ == "__main__":
    main()

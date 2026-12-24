"""
Calibration de l'anti-fraude (core/tracking.py), sur des photos.

1. Défi « tournez la tête » (critère principal) : une étape est validée quand la
   coordonnée `a` du nez (repère yeux, bouche ; médiane des 3 dernières images)
   s'écarte de la position de face d'au moins le seuil, du côté demandé.
     - photo plate : une photo de chaque personne déformée 150 fois (perspective,
       rotation, distance, recompression JPEG), comme un téléphone qu'on bouge ;
       on compte les images où la photo semblerait avoir « tourné la tête » : c'est
       le taux de FAUSSE ROTATION (il en faut une par étape, du bon côté, au bon moment) ;
     - vrais visages : amplitude de `a` sur les photos d'une même personne
       (les poses guidées de l'enrôlement web montrent une tête qui tourne).

2. Modèle InsightFace (veto) : distribution du score « vrai visage » sur les
   vrais visages, et sur des fraudes réelles si `--fraudes` contient des photos
   d'écrans ou de tirages filmés par la webcam (docs/protocole_tests.md, §5).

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
from core.tracking import HeadTurnChallenge, parallax_coords  # noqa: E402

THRESHOLDS = (0.20, 0.25, 0.30, 0.35)


def images(folder: Path):
    return sorted(p for p in folder.rglob("*") if p.suffix.lower() in config.IMAGE_EXTENSIONS)


def parallax_of(engine: FaceEngine, img) -> float | None:
    face = largest_face(engine.detect(img)) if img is not None else None
    coords = parallax_coords(face.kps) if face is not None else None
    return None if coords is None else coords[0]


def flat_photo_values(engine: FaceEngine, img, rng, n: int = 150) -> list[float]:
    """Valeurs de `a` pour une photo plate bougée dans tous les sens devant la caméra.
    On suit TOUJOURS le même visage (celui dont le nez correspond au nez transformé) :
    les photos du dataset contiennent souvent une personne en arrière-plan."""
    ref = largest_face(engine.detect(img))
    if ref is None:
        return []
    h, w = img.shape[:2]
    corners = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    scale, ref_size = 640 / w, float(ref.bbox[2] - ref.bbox[0])
    values = []
    for _ in range(n):
        tilt = cv2.getPerspectiveTransform(corners, np.float32(corners + rng.uniform(-0.18, 0.18, (4, 2)) * [w, h]))
        turn = np.vstack([cv2.getRotationMatrix2D((w / 2, h / 2), rng.uniform(-25, 25), rng.uniform(0.6, 1.2)),
                          [0, 0, 1]])
        H = turn @ tilt
        warped = cv2.warpPerspective(img, H, (w, h), borderMode=cv2.BORDER_REPLICATE)
        small = cv2.resize(warped, (640, int(640 * h / w)))
        warped = cv2.imdecode(cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 75])[1], cv2.IMREAD_COLOR)
        faces = engine.detect(warped)
        if not faces:
            continue
        nose = cv2.perspectiveTransform(ref.kps[2].reshape(1, 1, 2).astype(np.float32), H)[0, 0] * scale
        same = min(faces, key=lambda f: np.linalg.norm(f.kps[2] - nose))
        coords = parallax_coords(same.kps)
        if coords is not None and np.linalg.norm(same.kps[2] - nose) < 0.2 * ref_size * scale:
            values.append(coords[0])
    return values


def false_turns(values: list[float]) -> np.ndarray:
    """Écart à la position de face, image par image, comme le calcule le défi :
    référence = médiane des premières images, puis médiane glissante de 3 images."""
    base = float(np.median(values[:HeadTurnChallenge.BASELINE_FRAMES]))
    rest = values[HeadTurnChallenge.BASELINE_FRAMES:]
    n = HeadTurnChallenge.SMOOTH_FRAMES
    return np.array([abs(float(np.median(rest[max(0, i - n + 1):i + 1])) - base) for i in range(len(rest))])


def relief(engine: FaceEngine, folders: list[Path]):
    rng = np.random.default_rng(0)
    print(f"\n1. DÉFI « TOURNEZ LA TÊTE » — seuil actuel : écart >= {config.LIVENESS_CHALLENGE_TURN} "
          f"par étape, {config.LIVENESS_CHALLENGE_STEPS} étapes")
    print("   Photo plate bougée : % d'images où elle semblerait avoir tourné la tête")
    print(f"   {'personne':<12} " + " ".join(f"{'>= ' + str(t):>8}" for t in THRESHOLDS) + "   | vraie tête : amplitude de a")
    everything = []
    for folder in folders:
        for person in sorted(p for p in folder.iterdir() if p.is_dir()):
            paths = images(person)
            real = [a for a in (parallax_of(engine, cv2.imread(str(p))) for p in paths) if a is not None]
            flat = flat_photo_values(engine, cv2.imread(str(paths[0])), rng) if paths else []
            if len(flat) < 20:
                print(f"   {person.name:<12} (photo de référence inexploitable une fois déformée)")
                continue
            offsets = false_turns(flat)
            everything.append(offsets)
            amplitude = f"{min(real):+.2f} .. {max(real):+.2f}" if real else "-"
            print(f"   {person.name:<12} " + " ".join(f"{np.mean(offsets >= t) * 100:7.2f}%" for t in THRESHOLDS)
                  + f"   | {amplitude}")
    if everything:
        allv = np.concatenate(everything)
        print(f"   {'TOUS':<12} " + " ".join(f"{np.mean(allv >= t) * 100:7.2f}%" for t in THRESHOLDS))
    print("   Une vraie personne dépasse le seuil en tournant la tête du côté demandé ;")
    print("   une photo devrait le faire à chaque étape, du bon côté et au bon moment.")


def model(engine: FaceEngine, kind: str, folder: Path):
    scores, skipped = [], 0
    for path in images(folder):
        img = cv2.imread(str(path))
        face = largest_face(engine.detect(img)) if img is not None else None
        score = engine.live_score(img, face) if face is not None else None
        if score is None:
            skipped += 1
        else:
            scores.append(score)
    s = np.array(scores)
    print(f"\n   {kind} — {folder} : {len(s)} visages, {skipped} ignorés")
    if len(s):
        print("     quantiles 1 / 5 / 25 / 50 % :", np.round(np.percentile(s, [1, 5, 25, 50]), 3))
        what = "vrais visages sous le seuil" if kind == "RÉELS" else "fraudes sous le seuil (détectées)"
        for t in (0.5, 0.8, 0.95):
            print(f"     seuil {t:<4} : {np.mean(s < t) * 100:5.1f} % de {what} (une image)")


def main():
    p = argparse.ArgumentParser(description="Calibration de l'anti-fraude")
    p.add_argument("--reels", type=Path, nargs="*", default=[config.DATASET_DIR, config.TEST_DATASET_DIR])
    p.add_argument("--fraudes", type=Path, nargs="*", default=[config.ROOT_DIR / "conditions" / "fraude"])
    args = p.parse_args()

    engine = FaceEngine(liveness_model=load_liveness_model(), det_size=config.DET_SIZE)
    relief(engine, [f for f in args.reels if f.is_dir()][:1])

    print(f"\n2. MODÈLE INSIGHTFACE (veto : fraude si médiane des {config.LIVENESS_WINDOW} dernières images "
          f"< {config.LIVENESS_SPOOF_THRESHOLD})")
    if engine.liveness is None:
        print("   modèle indisponible (InsightFace >= 2.2 requis) : veto désactivé")
        return
    for folder in args.reels:
        if folder.is_dir():
            model(engine, "RÉELS", folder)
    for folder in args.fraudes:
        if folder.is_dir():
            model(engine, "FRAUDES", folder)
        else:
            print(f"\n   (pas de dossier de fraudes : {folder} — voir docs/protocole_tests.md §5)")


if __name__ == "__main__":
    main()

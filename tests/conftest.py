"""Environnement de test isolé : dossiers temporaires, pas de Supabase, pas de
vrai modèle InsightFace. Les variables sont posées AVANT l'import de core.config
(lu une seule fois, à l'import)."""

import os
import tempfile
from pathlib import Path

import numpy as np
import pytest

_TMP = Path(tempfile.mkdtemp(prefix="faceguard-tests-"))
os.environ.update({
    "FACE_DATASET_DIR": str(_TMP / "dataset"),
    "FACE_MODELS_DIR": str(_TMP / "models"),
    "FACE_DOCS_DIR": str(_TMP / "docs"),
    "FACE_TIMEZONE": "Europe/Paris",
    "FACEGUARD_ADMIN_PASSWORD": "mot-de-passe-de-test",
    "FACEGUARD_SECRET_KEY": "cle-de-test",
    # Vides (et non absentes) : load_dotenv ne les remplace donc pas par web/.env.
    "SUPABASE_URL": "",
    "SUPABASE_KEY": "",
})


def unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


class FakeFace:
    """Imite un objet Face d'insightface : bbox, kps, score, embedding normalisé."""

    def __init__(self, embedding, bbox=(100, 100, 200, 220), det_score=0.9):
        self.normed_embedding = unit(embedding)
        self.bbox = np.asarray(bbox, dtype=np.float32)
        self.kps = np.array([[130, 140], [170, 140], [150, 170], [135, 195], [165, 195]], dtype=np.float32)
        self.det_score = det_score


class FakeFaceApp:
    """Détecteur factice : renvoie toujours les visages qu'on lui donne."""

    def __init__(self, faces=()):
        self.faces = list(faces)

    def get(self, image):
        return list(self.faces)


@pytest.fixture
def base_vectors():
    rng = np.random.default_rng(0)
    return {name: unit(rng.normal(size=512)) for name in ("alice", "bob")}


@pytest.fixture
def engine(base_vectors, tmp_path):
    from core.engine import FaceEngine

    eng = FaceEngine(encodings_path=tmp_path / "base.npz", face_app=FakeFaceApp())
    rng = np.random.default_rng(1)
    encodings, names = [], []
    for name, vec in base_vectors.items():
        for _ in range(5):
            encodings.append(unit(vec + 0.01 * rng.normal(size=512)))
            names.append(name)
    eng.set_gallery(np.stack(encodings), names)
    return eng

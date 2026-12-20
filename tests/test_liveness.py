"""Modèle de vivacité InsightFace côté moteur (le veto côté suivi est testé dans test_tracking)."""

import numpy as np
from conftest import FakeFace, FakeFaceApp, unit

from core.engine import FaceEngine


class FakeLiveness:
    def __init__(self, result):
        self.result, self.calls = result, 0

    def predict(self, image, kps):
        self.calls += 1
        return self.result


def test_moteur_fournit_le_score(base_vectors):
    face = FakeFace(base_vectors["alice"])
    eng = FaceEngine(face_app=FakeFaceApp([face]), liveness_model=FakeLiveness({"status": "ok", "live_score": 0.97}))
    eng.set_gallery(np.stack([unit(base_vectors["alice"])]), ["alice"])
    assert eng.analyze(np.zeros((10, 10, 3), np.uint8))[0]["live_score"] == 0.97
    rejected = FakeLiveness({"status": "input_rejected", "live_score": None})
    eng.liveness = rejected
    assert eng.analyze(np.zeros((10, 10, 3), np.uint8))[0]["live_score"] is None


def test_moteur_sans_modele_n_ajoute_rien(base_vectors):
    eng = FaceEngine(face_app=FakeFaceApp([FakeFace(base_vectors["alice"])]))
    assert "live_score" not in eng.analyze(np.zeros((10, 10, 3), np.uint8))[0]

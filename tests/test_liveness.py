"""Vivacité par modèle : décision sur la médiane des derniers scores d'une piste."""

import numpy as np
from conftest import FakeFace, FakeFaceApp, unit

from core import config
from core.engine import FaceEngine
from core.tracking import LIVE, PENDING, SPOOF, FaceTracker


def det(score, identity="alice"):
    return {"box": [100, 100, 200, 220], "kps": [[130, 140], [170, 140], [150, 170], [135, 195], [165, 195]],
            "identity": identity, "person_id": "id-" + identity, "similarity": 0.8, "det_score": 0.9,
            "live_score": score}


def run(tracker, scores):
    return [tracker.update([det(s)])[0] for s in scores]


def tracker():
    return FaceTracker(smoothing=15, live_window=5, live_threshold=0.8, spoof_threshold=0.5)


def test_vrai_visage_malgre_quelques_images_douteuses():
    # Comme dans le dataset : la plupart des images > 0.95, quelques-unes très basses.
    results = run(tracker(), [0.99, 0.31, 0.98, 0.97, 0.63])
    assert results[-1]["liveness"] == LIVE and results[-1]["confirmed"]
    assert results[0]["liveness"] == PENDING and results[0]["liveness_progress"] == 0.2


def test_photo_detectee_meme_si_elle_bouge():
    # L'ancien critère géométrique laissait passer une photo bougée ; le modèle non.
    results = run(tracker(), [0.12, 0.05, 0.30, 0.08, 0.21])
    assert results[-1]["liveness"] == SPOOF
    assert results[-1]["identity"] == config.SPOOF_LABEL and results[-1]["raw_identity"] == "alice"
    assert not results[-1]["confirmed"]


def test_photo_glissee_apres_validation():
    # Avant : une piste « vivante » le restait pour toujours.
    results = run(tracker(), [0.99] * 5 + [0.05] * 3)
    assert results[4]["liveness"] == LIVE
    assert results[-1]["liveness"] == SPOOF


def test_zone_d_incertitude():
    assert run(tracker(), [0.7] * 5)[-1]["liveness"] == PENDING


def test_visage_trop_pres_du_bord_attend():
    results = run(tracker(), [None] * 6)
    assert results[-1]["liveness"] == PENDING and results[-1]["live_score"] is None


def test_repli_geometrique_sans_modele():
    d = det(0.99)
    del d["live_score"]                                    # moteur sans modèle de vivacité
    t = FaceTracker(smoothing=3, live_window=5)
    results = [t.update([dict(d)])[0] for _ in range(3)]
    assert results[-1]["liveness"] == SPOOF                # ratio constant -> photo immobile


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

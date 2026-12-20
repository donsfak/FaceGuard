"""Suivi des visages et vivacité par relief (épreuve « tournez la tête »)."""

import numpy as np
import pytest

from core import config
from core.tracking import LIVE, PENDING, SPOOF, TURN_HEAD_HINT, FaceTracker, parallax_coords

# Points clés de face : œil gauche, œil droit, nez, coin gauche et droit de la bouche.
FRONT = np.array([[130, 140], [170, 140], [150, 170], [135, 195], [165, 195]], dtype=float)


def turned(yaw):
    """Vraie tête tournée : le nez (en relief) se décale vers un œil, la bouche un peu moins."""
    kps = FRONT.copy()
    kps[2, 0] += 18 * yaw
    kps[3:, 0] += 6 * yaw
    return kps


def moved_photo(angle_deg, scale, tx, ty, shear=0.0):
    """Photo plate bougée : transformation affine quelconque des mêmes points."""
    t = np.radians(angle_deg)
    A = scale * np.array([[np.cos(t), -np.sin(t)], [np.sin(t), np.cos(t)]]) @ np.array([[1, shear], [0, 1]])
    return FRONT @ A.T + [tx, ty]


def det(kps, identity="alice"):
    x1, y1 = kps.min(axis=0) - 20
    x2, y2 = kps.max(axis=0) + 20
    return {"box": [float(x1), float(y1), float(x2), float(y2)], "kps": kps.tolist(), "identity": identity,
            "person_id": "id-" + identity, "similarity": 0.8, "det_score": 0.9}


def run(tracker, sequence, identity="alice"):
    return [tracker.update([det(k, identity)])[0] for k in sequence]


def tracker(**kw):
    return FaceTracker(**{"smoothing": 15, "parallax_threshold": 0.25, "parallax_window": 20, **kw})


def test_coordonnees_invariantes_pour_une_photo():
    a0 = parallax_coords(FRONT)
    for args in [(30, 1.5, 40, -20), (-20, 0.6, 0, 0, 0.3), (5, 1.0, 100, 100, -0.4)]:
        assert parallax_coords(moved_photo(*args)) == pytest.approx(a0, abs=1e-9)


def test_vraie_tete_qui_tourne_est_vivante():
    results = run(tracker(), [turned(y) for y in np.linspace(-1, 1, 12)])
    assert results[0]["liveness"] == PENDING and results[0]["liveness_hint"] == TURN_HEAD_HINT
    assert results[-1]["liveness"] == LIVE and results[-1]["confirmed"]
    assert results[-1]["liveness_hint"] is None


def test_photo_bougee_dans_tous_les_sens_n_est_jamais_validee():
    # Le cas réel qui passait l'ancien critère : téléphone tenu en main, incliné, tourné.
    rng = np.random.default_rng(0)
    sequence = [moved_photo(rng.uniform(-30, 30), rng.uniform(0.6, 1.4), *rng.uniform(-60, 60, 2),
                            rng.uniform(-0.4, 0.4)) for _ in range(40)]
    results = run(tracker(), sequence)
    assert all(r["liveness"] == PENDING and not r["confirmed"] for r in results)


def test_personne_immobile_doit_tourner_la_tete():
    results = run(tracker(), [FRONT] * 20)
    assert results[-1]["liveness"] == PENDING and results[-1]["liveness_hint"] == TURN_HEAD_HINT


def test_bruit_des_points_cles_ne_suffit_pas():
    rng = np.random.default_rng(1)
    results = run(tracker(), [FRONT + rng.normal(0, 1.0, FRONT.shape) for _ in range(20)])
    assert results[-1]["liveness"] == PENDING


def test_personne_validee_qui_s_immobilise_reste_validee():
    # Constaté en test réel : une personne assise repassait « à vérifier » dès que
    # les images où elle tournait la tête sortaient de la fenêtre glissante.
    t = tracker(parallax_window=10)
    run(t, [turned(y) for y in np.linspace(-1, 1, 10)])
    results = run(t, [FRONT] * 30)
    assert results[-1]["liveness"] == LIVE


def test_visage_qui_sort_de_l_image_doit_refaire_l_epreuve():
    t = tracker(parallax_window=10)
    run(t, [turned(y) for y in np.linspace(-1, 1, 10)])
    for _ in range(t.max_missed + 1):
        t.update([])                      # plus personne devant la caméra
    assert run(t, [FRONT])[-1]["liveness"] == PENDING


def test_veto_apres_validation():
    t = tracker(live_window=3, spoof_threshold=0.5)
    run(t, [turned(y) for y in np.linspace(-1, 1, 10)])
    out = [t.update([{**det(FRONT), "live_score": 0.1}])[0] for _ in range(3)]
    assert out[-1]["liveness"] == SPOOF


def test_changement_d_identite_efface_les_preuves():
    # Un inconnu tourne la tête (piste « vivante »), puis présente une photo d'alice.
    t = tracker(smoothing=3)
    run(t, [turned(y) for y in np.linspace(-1, 1, 10)], identity=config.UNKNOWN_LABEL)
    results = run(t, [FRONT] * 4, identity="alice")
    assert results[-1]["identity"] == "alice" and results[-1]["liveness"] == PENDING
    assert not results[-1]["confirmed"]


def test_vivacite_desactivee():
    results = run(FaceTracker(liveness=False, smoothing=3), [FRONT] * 3)
    assert results[-1]["liveness"] == "Désactivé" and results[-1]["confirmed"]


def test_veto_du_modele():
    t = tracker(live_window=5, spoof_threshold=0.5)
    out = [t.update([{**det(turned(y)), "live_score": 0.1}])[0] for y in np.linspace(-1, 1, 6)]
    assert out[-1]["liveness"] == SPOOF and out[-1]["identity"] == config.SPOOF_LABEL
    assert out[-1]["raw_identity"] == "alice"

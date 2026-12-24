"""Suivi des visages et vivacité : défi aléatoire « tournez la tête vers votre gauche /
droite » (anti-rejeu) et veto du modèle."""

import random

import numpy as np
import pytest

from core import config
from core.tracking import (
    HINT_CENTER,
    HINT_LOCKED,
    HINT_LOOK,
    LEFT,
    LIVE,
    PENDING,
    RIGHT,
    SPOOF,
    ChallengeGuard,
    FaceTracker,
    HeadTurnChallenge,
    parallax_coords,
)

# Points clés de face : œil gauche, œil droit, nez, coin gauche et droit de la bouche (image brute).
FRONT = np.array([[130, 140], [170, 140], [150, 170], [135, 195], [165, 195]], dtype=float)
FRAME_S = 0.1                       # 10 images par seconde


def turned(yaw):
    """Vraie tête tournée (yaw > 0 : vers SA gauche, donc vers la droite de l'image brute) :
    le nez (en relief) se décale vers un œil, la bouche un peu moins."""
    kps = FRONT.copy()
    kps[2, 0] += 18 * yaw
    kps[3:, 0] += 6 * yaw
    return kps


TOWARD = {LEFT: turned(1.5), RIGHT: turned(-1.5)}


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


class Clock:
    def __init__(self):
        self.t = 1000.0

    def tick(self):
        self.t += FRAME_S
        return self.t


def tracker(seed=0, **kw):
    return FaceTracker(**{"smoothing": 15, "challenge_steps": 3, "rng": random.Random(seed), **kw})


def run(t, clock, sequence, identity="alice", **extra):
    return [t.update([{**det(k, identity), **extra}], now=clock.tick())[0] for k in sequence]


def follow(t, clock, identity="alice", max_frames=200, **extra):
    """Une vraie personne : regarde la caméra, puis tourne du côté demandé."""
    results, kps = [], FRONT
    for _ in range(max_frames):
        r = t.update([{**det(kps, identity), **extra}], now=clock.tick())[0]
        results.append(r)
        if r["liveness"] != PENDING:
            break
        kps = TOWARD[r["challenge_direction"]] if r["challenge_direction"] else FRONT
    return results


def directions_of(results):
    """Côtés demandés, dans l'ordre (une entrée par consigne)."""
    seq, previous = [], None
    for r in results:
        d = r["challenge_direction"]
        if d and previous is None:
            seq.append(d)
        previous = d
    return seq


# ------------------------------------------------------------------ géométrie
def test_coordonnees_invariantes_pour_une_photo():
    a0 = parallax_coords(FRONT)
    for args in [(30, 1.5, 40, -20), (-20, 0.6, 0, 0, 0.3), (5, 1.0, 100, 100, -0.4)]:
        assert parallax_coords(moved_photo(*args)) == pytest.approx(a0, abs=1e-9)


def test_tete_tournee_vers_sa_gauche_augmente_a():
    # Tête 3D projetée par une caméra de face (image brute, non mirroir) : sa gauche
    # apparaît à droite de l'image. Ordre InsightFace : l'œil à gauche de l'image d'abord.
    pts = {"oeil_g": (3, 0, 0), "oeil_d": (-3, 0, 0), "nez": (0, -2.5, 3), "bouche_g": (1.8, -5, 0.5),
           "bouche_d": (-1.8, -5, 0.5)}

    def a_for(yaw_deg):              # yaw > 0 : vers SA gauche
        t = np.radians(yaw_deg)
        rot = np.array([[np.cos(t), 0, np.sin(t)], [0, 1, 0], [-np.sin(t), 0, np.cos(t)]])
        img = {}
        for k, p in pts.items():
            x, y, z = rot @ np.array(p, float)
            img[k] = (320 + 400 * x / (60 - z), 240 - 400 * y / (60 - z))
        return parallax_coords([img["oeil_d"], img["oeil_g"], img["nez"], img["bouche_d"], img["bouche_g"]])[0]

    assert a_for(25) - a_for(0) > 0.2 and a_for(-25) - a_for(0) < -0.2
    # Les points de test suivent la même convention.
    assert parallax_coords(TOWARD[LEFT])[0] - parallax_coords(FRONT)[0] >= config.LIVENESS_CHALLENGE_TURN
    assert parallax_coords(FRONT)[0] - parallax_coords(TOWARD[RIGHT])[0] >= config.LIVENESS_CHALLENGE_TURN


# ------------------------------------------------------------------ le défi
def test_defi_tire_au_sort():
    sequences = {tuple(HeadTurnChallenge(steps=3).directions) for _ in range(60)}
    assert len(sequences) > 1 and all(len(s) == 3 for s in sequences)
    assert all(d in (LEFT, RIGHT) for s in sequences for d in s)


def test_personne_qui_suit_le_defi_est_validee():
    t, clock = tracker(seed=3), Clock()
    results = follow(t, clock)
    assert results[0]["liveness"] == PENDING and results[0]["liveness_hint"] == HINT_LOOK
    assert results[-1]["liveness"] == LIVE and results[-1]["confirmed"]
    assert results[-1]["liveness_hint"] is None and results[-1]["challenge_direction"] is None
    asked_sides = directions_of(results)
    assert len(asked_sides) == 3
    assert any(r["liveness_hint"] == HINT_CENTER for r in results)          # retour de face entre deux étapes
    assert results[-1]["liveness_progress"] == 1.0


def test_consigne_indique_le_cote_demande():
    t, clock = tracker(seed=3), Clock()
    first_turn = next(r for r in follow(t, clock) if r["challenge_direction"])
    side = first_turn["challenge_direction"]
    assert first_turn["liveness_hint"] == f"Tournez la tête vers votre {side}"


def test_video_rejouee_qui_tourne_du_mauvais_cote():
    # Une vidéo ne connaît pas la suite : elle tourne toujours vers la gauche quand
    # une consigne s'affiche. Défi dont la première étape demande la droite.
    seed = next(s for s in range(100) if HeadTurnChallenge(steps=3, rng=random.Random(s)).directions[0] == RIGHT)
    t, clock = tracker(seed=seed, max_challenge_failures=1), Clock()
    out, kps = [], FRONT
    for _ in range(80):
        r = t.update([det(kps)], now=clock.tick())[0]
        out.append(r)
        if r["liveness"] != PENDING:
            break
        kps = TOWARD[LEFT] if r["challenge_direction"] else FRONT        # ignore le côté demandé
    assert out[-1]["liveness"] == SPOOF and out[-1]["identity"] == config.SPOOF_LABEL
    assert out[-1]["raw_identity"] == "alice" and not out[-1]["confirmed"]


def test_tourner_avant_la_consigne_est_un_echec():
    t, clock = tracker(max_challenge_failures=2), Clock()
    run(t, clock, [FRONT] * 5)                               # calibrage
    run(t, clock, [turned(1.5)] * 3)                         # tourne pendant l'attente
    assert t.tracks[0].challenge_failures == 1
    results = run(t, clock, [FRONT] * 5 + [turned(-1.5)] * 3)
    assert t.tracks[0].challenge_failures == 2 and results[-1]["liveness"] == SPOOF


def test_deux_echecs_donnent_une_alerte_puis_la_piste_reste_en_fraude():
    t, clock = tracker(), Clock()
    for _ in range(2):
        run(t, clock, [FRONT] * 5 + [turned(1.5)] * 3)
    assert run(t, clock, [FRONT] * 10)[-1]["liveness"] == SPOOF
    # La même personne qui suit maintenant les consignes reste en fraude sur cette piste.
    assert follow(t, clock, max_frames=60)[-1]["liveness"] == SPOOF


def test_inaction_relance_un_defi_sans_penalite():
    t, clock = tracker(challenge_timeout_s=1.0), Clock()
    results = run(t, clock, [FRONT] * 100)                  # 10 s sans jamais tourner
    assert all(r["liveness"] == PENDING for r in results)
    assert t.tracks[0].challenge_failures == 0
    assert follow(t, clock)[-1]["liveness"] == LIVE          # puis elle suit la consigne


def test_calibrage_attend_une_tete_stable():
    t, clock = tracker(), Clock()
    swinging = [turned(y) for y in [1.5, -1.5] * 10]         # la tête bouge sans arrêt
    results = run(t, clock, swinging)
    assert all(r["liveness_hint"] == HINT_LOOK and r["challenge_direction"] is None for r in results)
    assert t.tracks[0].challenge_failures == 0


def test_verrouillage_par_identite_partage_entre_scanners():
    guard = ChallengeGuard(max_failures=3, window_s=600)
    clock = Clock()
    # Trois essais ratés, sur deux scanners différents (un nouveau tracker = une page rechargée).
    for seed in range(3):
        t = tracker(seed=seed, guard=guard, max_challenge_failures=5)
        run(t, clock, [FRONT] * 5 + [turned(1.5)] * 3)
    other = tracker(seed=9, guard=guard)
    results = follow(other, clock, max_frames=60)
    assert all(r["liveness"] == PENDING for r in results)
    assert results[-1]["liveness_hint"] == HINT_LOCKED
    # Un autre visage n'est pas concerné.
    assert follow(tracker(seed=9, guard=guard), clock, identity="bob")[-1]["liveness"] == LIVE
    # Dix minutes plus tard, alice peut de nouveau être validée.
    clock.t += 601
    assert follow(other, clock)[-1]["liveness"] == LIVE


def test_photo_bougee_dans_tous_les_sens_n_est_jamais_validee():
    # Le cas réel qui passait l'ancien critère : téléphone tenu en main, incliné, tourné.
    rng = np.random.default_rng(0)
    sequence = [moved_photo(rng.uniform(-30, 30), rng.uniform(0.6, 1.4), *rng.uniform(-60, 60, 2),
                            rng.uniform(-0.4, 0.4)) for _ in range(200)]
    results = run(tracker(), Clock(), sequence)
    assert all(r["liveness"] == PENDING and not r["confirmed"] for r in results)


def test_bruit_des_points_cles_ne_valide_pas():
    rng = np.random.default_rng(1)
    results = run(tracker(), Clock(), [FRONT + rng.normal(0, 1.0, FRONT.shape) for _ in range(100)])
    assert all(r["liveness"] == PENDING for r in results)


def test_inconnu_sans_defi():
    results = run(tracker(), Clock(), [FRONT] * 10, identity=config.UNKNOWN_LABEL)
    assert all(r["liveness"] == PENDING and r["liveness_hint"] is None for r in results)


# ------------------------------------------------------------------ après validation
def test_personne_validee_qui_s_immobilise_reste_validee():
    # Constaté en test réel : une personne assise repassait « à vérifier » dès qu'elle cessait de bouger.
    t, clock = tracker(), Clock()
    follow(t, clock)
    assert run(t, clock, [FRONT] * 30)[-1]["liveness"] == LIVE


def test_visage_qui_sort_de_l_image_doit_refaire_le_defi():
    t, clock = tracker(), Clock()
    follow(t, clock)
    for _ in range(t.max_missed + 1):
        t.update([], now=clock.tick())                      # plus personne devant la caméra
    assert run(t, clock, [FRONT])[-1]["liveness"] == PENDING


def test_veto_apres_validation():
    t, clock = tracker(live_window=3, spoof_threshold=0.5), Clock()
    follow(t, clock)
    out = run(t, clock, [FRONT] * 3, live_score=0.1)
    assert out[-1]["liveness"] == SPOOF


def test_changement_d_identite_efface_les_preuves():
    # Alice réussit le défi, puis la piste est reprise par une photo de bob.
    t, clock = tracker(smoothing=3), Clock()
    follow(t, clock)
    results = run(t, clock, [FRONT] * 4, identity="bob")
    assert results[-1]["identity"] == "bob" and results[-1]["liveness"] == PENDING
    assert not results[-1]["confirmed"]


def test_vivacite_desactivee():
    results = run(FaceTracker(liveness=False, smoothing=3), Clock(), [FRONT] * 3)
    assert results[-1]["liveness"] == "Désactivé" and results[-1]["confirmed"]


def test_veto_du_modele():
    t, clock = tracker(live_window=5, spoof_threshold=0.5), Clock()
    out = run(t, clock, [turned(y) for y in np.linspace(-1, 1, 6)], live_score=0.1)
    assert out[-1]["liveness"] == SPOOF and out[-1]["identity"] == config.SPOOF_LABEL
    assert out[-1]["raw_identity"] == "alice"

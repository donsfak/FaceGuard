"""
Suivi temporel des visages d'une frame à l'autre + détection de vivacité.

Pourquoi un suivi ?
  Sur une seule image, la reconnaissance peut hésiter (flou, visage tourné).
  On associe chaque visage à une "piste" (track) grâce à la position de son
  centre, puis on fait un vote majoritaire sur les N dernières prédictions :
  l'identité affichée est beaucoup plus stable.

IMPORTANT : un FaceTracker contient l'état d'UNE caméra. Dans la webapp,
chaque connexion WebSocket a son propre tracker (avant, un tracker global
mélangeait les visages de deux navigateurs ouverts en même temps).

Vivacité (anti-fraude) : une photo est PLATE, une tête est en 3D.
  On exprime le nez dans le repère formé par l'œil gauche l, l'œil droit r et le
  milieu de la bouche m :   nez = l + a·(r − l) + b·(m − l).
  Une transformation affine (déplacer, tourner, incliner, rapprocher une photo)
  ne change pas (a, b) : pour une photo, `a` reste constant. Quand une vraie tête
  tourne, le nez (en relief) se décale vers un œil et `a` varie fortement.
  Mesuré sur nos données (scripts/calibrer_vivacite.py) : sur des fenêtres de 20
  images d'une photo bougée dans tous les sens (inclinaison, rotation, distance,
  recompression JPEG), l'étendue de `a` dépasse 0.35 dans 0.02 % des fenêtres et
  n'a jamais atteint 0.40 (6 visages x 3000 fenêtres) ; une vraie tête qui tourne
  la fait varier de 0.5 à 0.85.
  Une personne immobile ne peut pas être distinguée d'une photo : le scanner lui demande donc de tourner
  la tête (épreuve active), et la piste reste « en attente » sans pointage tant
  que ce relief n'a pas été observé. Une fois observé, le statut est acquis tant
  que la MÊME personne est suivie sans interruption (sinon une personne assise
  repasserait « à vérifier » dès qu'elle cesse de bouger — constaté en test réel).
  Il est perdu si l'identité change sur la piste, si le visage sort de l'image,
  ou sur veto du modèle.

  L'ancien critère (variance de distance(nez, yeux) / distance(yeux)) n'était pas
  invariant : incliner un téléphone change cette distance, et une photo bougée
  passait — constaté en test réel.

  Le modèle de vivacité d'InsightFace, s'il est chargé, sert de VETO : une médiane
  de score très basse déclare une fraude (photo imprimée grossière...). Seul, il
  n'est pas fiable sur une image webcam (0.91 pour une photo sur téléphone).
"""

from __future__ import annotations

import itertools
from collections import Counter, deque
from dataclasses import dataclass, field

import numpy as np

from core import config

LIVE, SPOOF, PENDING, DISABLED = "VIVANT", "SPOOF (Photo)", "Analyse...", "Désactivé"
# Consigne affichée tant que le relief n'a pas été observé (épreuve active).
TURN_HEAD_HINT = "Tournez légèrement la tête à gauche puis à droite"


def parallax_coords(kps) -> tuple[float, float] | None:
    """(a, b) : le nez dans le repère (œil gauche, œil droit, milieu de la bouche).
    Invariant pour une image plate ; None si les points sont dégénérés."""
    l, r, n, ml, mr = np.asarray(kps, dtype=np.float64)[:5]
    m = (ml + mr) / 2.0
    basis = np.column_stack([r - l, m - l])
    if abs(np.linalg.det(basis)) < 1e-6:
        return None
    a, b = np.linalg.solve(basis, n - l)
    return float(a), float(b)


def spread(values) -> float:
    """Étendue robuste (10e-90e centile) : quelques points clés mal placés (visage
    petit ou flou) ne suffisent pas à valider le relief."""
    if len(values) < 2:
        return 0.0
    v = np.asarray(values, dtype=np.float64)
    return float(np.percentile(v, 90) - np.percentile(v, 10))


_track_ids = itertools.count(1)


@dataclass
class Track:
    centroid: tuple
    size: float
    history: deque
    parallax: deque           # coordonnée `a` du nez, une par image
    live_scores: deque        # scores du modèle de vivacité (si chargé)
    id: int = field(default_factory=lambda: next(_track_ids))
    missed: int = 0
    evidence_for: str | None = None   # identité pour laquelle les preuves de vivacité ont été accumulées
    live_confirmed: bool = False      # relief observé pour cette identité, sur cette piste


class FaceTracker:
    def __init__(
        self,
        smoothing: int = config.SMOOTHING,
        liveness: bool = config.LIVENESS_ENABLED,
        max_missed: int = 5,
        min_votes: int = 3,
        parallax_threshold: float = config.LIVENESS_PARALLAX,
        parallax_window: int = config.LIVENESS_PARALLAX_WINDOW,
        live_window: int = config.LIVENESS_WINDOW,
        spoof_threshold: float = config.LIVENESS_SPOOF_THRESHOLD,
    ):
        self.smoothing = max(1, smoothing)
        self.liveness = liveness
        self.max_missed = max_missed
        self.min_votes = min_votes
        self.parallax_threshold = parallax_threshold
        self.parallax_window = max(2, parallax_window)
        self.live_window = max(1, live_window)
        self.spoof_threshold = spoof_threshold
        self.tracks: list[Track] = []

    def _match(self, detections):
        """Association visage <-> piste la plus proche (glouton sur toutes les paires).
        La distance maximale est relative à la taille du visage (et non 80 px fixes),
        donc indépendante de la résolution de la caméra."""
        pairs = []
        for di, det in enumerate(detections):
            x1, y1, x2, y2 = det["box"]
            c = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
            size = max(x2 - x1, y2 - y1, 1)
            for ti, tr in enumerate(self.tracks):
                d = float(np.hypot(c[0] - tr.centroid[0], c[1] - tr.centroid[1]))
                if d < 0.6 * max(size, tr.size):
                    pairs.append((d, di, ti))
        pairs.sort()
        det_to_track, used_d, used_t = {}, set(), set()
        for _, di, ti in pairs:
            if di in used_d or ti in used_t:
                continue
            det_to_track[di] = ti
            used_d.add(di)
            used_t.add(ti)
        return det_to_track

    def update(self, detections: list[dict]) -> list[dict]:
        """detections : sortie de FaceEngine.analyze(). Retourne les mêmes dicts
        enrichis de l'identité lissée et du statut de vivacité."""
        det_to_track = self._match(detections)
        seen = set()
        results = []

        for di, det in enumerate(detections):
            x1, y1, x2, y2 = det["box"]
            centroid = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
            size = float(max(x2 - x1, y2 - y1, 1))
            if di in det_to_track:
                track = self.tracks[det_to_track[di]]
            else:
                track = Track(centroid, size, deque(maxlen=self.smoothing),
                              deque(maxlen=self.parallax_window), deque(maxlen=self.live_window))
                self.tracks.append(track)
            track.centroid, track.size, track.missed = centroid, size, 0
            track.history.append((det["identity"], det["similarity"], det.get("person_id")))
            seen.add(track.id)

            votes = Counter(n for n, _, _ in track.history)
            identity, n_votes = votes.most_common(1)[0]
            sims = [s for n, s, _ in track.history if n == identity]
            similarity = float(np.mean(sims))
            person_id = next((pid for n, _, pid in reversed(track.history) if n == identity), None)

            # Un autre visage a repris la piste (ex. « Inconnu » qui présente une photo
            # de « falibeta » au même endroit) : les preuves de vivacité ne valent plus.
            if track.evidence_for != identity:
                track.parallax.clear()
                track.live_scores.clear()
                track.live_confirmed = False
                track.evidence_for = identity
            coords = parallax_coords(det["kps"])
            if coords is not None:
                track.parallax.append(coords[0])
            # Score absent si le visage est trop près du bord : on attend une image exploitable.
            if det.get("live_score") is not None:
                track.live_scores.append(det["live_score"])

            liveness, progress, live_score = self._liveness(track)
            is_real = liveness in (LIVE, DISABLED)
            if liveness == SPOOF:
                identity, person_id = config.SPOOF_LABEL, None

            known = identity not in (config.UNKNOWN_LABEL, config.SPOOF_LABEL)
            results.append({
                **det,
                "raw_identity": det["identity"],
                "raw_person_id": det.get("person_id"),
                "identity": identity,
                "person_id": person_id,
                "similarity": round(similarity, 4),
                "liveness": liveness,
                "is_real": is_real,
                "track_id": track.id,
                # 0 -> 1 : part du relief requis déjà observée
                "liveness_progress": progress,
                # consigne à afficher (épreuve active), None une fois la décision prise
                "liveness_hint": TURN_HEAD_HINT if liveness == PENDING else None,
                # médiane des scores du modèle InsightFace sur la piste (None sans modèle)
                "live_score": live_score,
                # "confirmed" = on peut enregistrer un pointage : identité connue,
                # stable sur plusieurs frames ET vivacité validée.
                "confirmed": bool(known and is_real and n_votes >= self.min_votes),
            })

        # Les pistes non vues sont gardées quelques frames (une détection ratée
        # ne remet plus l'historique à zéro), puis supprimées.
        for tr in self.tracks:
            if tr.id not in seen:
                tr.missed += 1
        self.tracks = [t for t in self.tracks if t.missed <= self.max_missed]
        return results

    def _liveness(self, track: Track) -> tuple[str, float, float | None]:
        """(statut, progression 0-1, médiane du modèle)."""
        if not self.liveness:
            return DISABLED, 1.0, None
        live_score = round(float(np.median(track.live_scores)), 4) if track.live_scores else None
        # Veto du modèle, même après validation : seulement sur une fenêtre complète
        # (une image isolée n'est pas fiable).
        if len(track.live_scores) >= self.live_window and live_score < self.spoof_threshold:
            track.live_confirmed = False
            return SPOOF, 1.0, live_score
        if track.live_confirmed:
            return LIVE, 1.0, live_score
        observed = spread(track.parallax)
        if observed >= self.parallax_threshold:
            track.live_confirmed = True
            return LIVE, 1.0, live_score
        return PENDING, round(min(1.0, observed / self.parallax_threshold), 2), live_score

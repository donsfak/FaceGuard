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

Vivacité (anti-spoofing) : deux méthodes.
  1. Modèle (par défaut) : le moteur fournit pour chaque visage un `live_score`,
     probabilité donnée par le modèle liveness.onnx d'InsightFace qu'il s'agisse
     d'un vrai visage et non d'une photo ou d'un écran. Une image seule n'est pas
     fiable (17 % des vrais visages du dataset passent sous 0.95 : flou, tête
     tournée), on décide donc sur la MÉDIANE des N dernières images de la piste,
     avec une zone d'incertitude entre les deux seuils. Le statut n'est jamais
     acquis définitivement : si une photo remplace le visage pendant le suivi,
     la piste repasse en fraude en N images.
  2. Géométrique (repli si le modèle n'est pas disponible) : variance du ratio
     distance(nez, milieu des yeux) / distance(yeux). Les micro-mouvements 3D
     d'un vrai visage le font varier ; une photo tenue immobile non. Limite
     connue : une photo qu'on bouge passe (constaté avec un téléphone tenu en main).
"""

from __future__ import annotations

import itertools
from collections import Counter, deque
from dataclasses import dataclass, field

import numpy as np

from core import config

LIVE, SPOOF, PENDING, DISABLED = "VIVANT", "SPOOF (Photo)", "Analyse...", "Désactivé"


def geometric_ratio(kps) -> float:
    kps = np.asarray(kps, dtype=np.float32)
    left_eye, right_eye, nose = kps[0], kps[1], kps[2]
    eye_dist = float(np.linalg.norm(left_eye - right_eye))
    if eye_dist == 0:
        return 0.0
    return float(np.linalg.norm(nose - (left_eye + right_eye) / 2.0)) / eye_dist


_track_ids = itertools.count(1)


@dataclass
class Track:
    centroid: tuple
    size: float
    history: deque
    ratios: deque
    live_scores: deque
    id: int = field(default_factory=lambda: next(_track_ids))
    missed: int = 0
    live_confirmed: bool = False


class FaceTracker:
    def __init__(
        self,
        smoothing: int = config.SMOOTHING,
        liveness: bool = config.LIVENESS_ENABLED,
        liveness_var_threshold: float = config.LIVENESS_VAR_THRESHOLD,
        max_missed: int = 5,
        min_votes: int = 3,
        live_window: int = config.LIVENESS_WINDOW,
        live_threshold: float = config.LIVENESS_LIVE_THRESHOLD,
        spoof_threshold: float = config.LIVENESS_SPOOF_THRESHOLD,
    ):
        self.smoothing = max(1, smoothing)
        self.liveness = liveness
        self.var_threshold = liveness_var_threshold
        self.live_window = max(1, live_window)
        self.live_threshold = live_threshold
        self.spoof_threshold = spoof_threshold
        self.max_missed = max_missed
        self.min_votes = min_votes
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
                track = Track(centroid, size, deque(maxlen=self.smoothing), deque(maxlen=self.smoothing),
                              deque(maxlen=self.live_window))
                self.tracks.append(track)
            track.centroid, track.size, track.missed = centroid, size, 0
            track.history.append((det["identity"], det["similarity"], det.get("person_id")))
            track.ratios.append(geometric_ratio(det["kps"]))
            # Score absent si le visage est trop près du bord : on attend une image exploitable.
            if det.get("live_score") is not None:
                track.live_scores.append(det["live_score"])
            seen.add(track.id)

            votes = Counter(n for n, _, _ in track.history)
            identity, n_votes = votes.most_common(1)[0]
            sims = [s for n, s, _ in track.history if n == identity]
            similarity = float(np.mean(sims))
            person_id = next((pid for n, _, pid in reversed(track.history) if n == identity), None)

            # --- Vivacité ---
            if not self.liveness:
                liveness, progress, live_score = DISABLED, 1.0, None
            elif "live_score" in det:                     # le moteur a un modèle de vivacité
                liveness, progress, live_score = self._model_liveness(track)
            else:
                liveness, progress, live_score = self._geometric_liveness(track)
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
                # 0 -> 1 pendant la collecte des images nécessaires à la décision
                "liveness_progress": progress,
                # médiane des scores du modèle sur la piste (None sans modèle)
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

    def _model_liveness(self, track: Track) -> tuple[str, float, float | None]:
        """Médiane des derniers scores du modèle : vivant au-dessus de live_threshold,
        fraude sous spoof_threshold, en cours entre les deux. Recalculée à chaque
        image : une piste « vivante » peut redevenir une fraude."""
        scores = track.live_scores
        median = round(float(np.median(scores)), 4) if scores else None
        if len(scores) < self.live_window:
            return PENDING, round(len(scores) / self.live_window, 2), median
        if median >= self.live_threshold:
            return LIVE, 1.0, median
        if median < self.spoof_threshold:
            return SPOOF, 1.0, median
        return PENDING, 1.0, median

    def _geometric_liveness(self, track: Track) -> tuple[str, float, None]:
        if track.live_confirmed:
            return LIVE, 1.0, None
        if len(track.ratios) < self.smoothing:
            return PENDING, round(len(track.ratios) / self.smoothing, 2), None
        if float(np.var(track.ratios)) >= self.var_threshold:
            # Une fois le mouvement 3D observé, la piste reste "vivante" :
            # une personne réelle qui s'immobilise ne bascule plus en FRAUDE.
            track.live_confirmed = True
            return LIVE, 1.0, None
        return SPOOF, 1.0, None

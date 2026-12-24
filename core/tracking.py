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
  tourne, le nez (en relief) se décale vers un œil et `a` varie fortement :
  il augmente quand la personne tourne la tête vers SA gauche (image brute de la
  caméra, sans effet miroir), il diminue vers sa droite.

  Défi aléatoire (anti-rejeu). Avant : il suffisait d'observer du relief (« tournez
  la tête à gauche puis à droite ») — une VIDÉO de la personne qui tourne la tête,
  passée sur un téléphone, montrait ce relief et était acceptée. Désormais le
  scanner demande une suite de côtés tirée au sort (secrets), par exemple
  « droite, droite, gauche » :
    1. calibrage : la position de face (`a` de référence) est mesurée tête stable ;
    2. pour chaque étape : attente de durée aléatoire, tête de face (tourner
       pendant l'attente = échec), puis consigne « tournez vers votre gauche /
       droite » : le bon côté valide l'étape, le mauvais côté = échec, rien
       pendant LIVENESS_CHALLENGE_TIMEOUT s = nouveau défi (sans pénalité) ;
    3. retour de face avant l'étape suivante.
  Une vidéo enregistrée ne connaît ni l'ordre ni le moment des consignes.
  Au 2e échec sur une piste : alerte de fraude ; au 3e échec en 10 min pour une
  même identité, elle ne peut plus être validée pendant 10 min (ChallengeGuard,
  partagé par tous les scanners) : impossible de rejouer la vidéo jusqu'à tomber
  sur la bonne suite. Limite assumée : une personne qui pilote en direct une
  vidéo ou un hypertrucage (deepfake) temps réel n'est pas arrêtée par ce défi.

  Le défi n'est demandé qu'aux visages reconnus (un inconnu ne peut pas être
  pointé). Une fois réussi, le statut est acquis tant que la MÊME personne est
  suivie sans interruption ; il est perdu si l'identité change sur la piste, si le
  visage sort de l'image, ou sur veto du modèle.

  Le modèle de vivacité d'InsightFace, s'il est chargé, sert de VETO : une médiane
  de score très basse déclare une fraude (photo imprimée grossière...). Seul, il
  n'est pas fiable sur une image webcam (0.91 pour une photo sur téléphone).
"""

from __future__ import annotations

import itertools
import secrets
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass, field

import numpy as np

from core import config

LIVE, SPOOF, PENDING, DISABLED = "VIVANT", "SPOOF (Photo)", "Analyse...", "Désactivé"

# Défi aléatoire : côtés demandés, du point de vue de la personne.
LEFT, RIGHT = "gauche", "droite"
_TURN_SIGN = {LEFT: 1.0, RIGHT: -1.0}       # signe de la variation de `a` (voir plus haut)
HINT_LOOK = "Regardez la caméra"
HINT_CENTER = "Revenez face à la caméra"
HINT_TURN = "Tournez la tête vers votre {}"
HINT_LOCKED = "Trop d'essais échoués : réessayez dans quelques minutes"
_RANDOM = secrets.SystemRandom()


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


@dataclass(frozen=True)
class ChallengeState:
    phase: str                 # calibrating | wait | turn | center | done | failed | timeout
    hint: str | None
    direction: str | None      # côté demandé pendant la phase « turn »
    step: int                  # étapes déjà réussies
    steps: int
    progress: float            # 0 -> 1


class HeadTurnChallenge:
    """Défi d'une piste : suite de côtés et d'attentes tirée au sort à la création.
    `update(a, now)` à chaque image ; `now` en secondes (time.monotonic)."""

    BASELINE_FRAMES = 5
    SMOOTH_FRAMES = 3
    WAIT_RANGE_S = (0.3, 1.0)

    def __init__(self, steps: int = config.LIVENESS_CHALLENGE_STEPS, turn: float = config.LIVENESS_CHALLENGE_TURN,
                 timeout_s: float = config.LIVENESS_CHALLENGE_TIMEOUT, rng=None):
        rng = rng or _RANDOM
        self.directions = [rng.choice((LEFT, RIGHT)) for _ in range(max(1, steps))]
        self.waits = [rng.uniform(*self.WAIT_RANGE_S) for _ in self.directions]
        self.turn, self.center, self.timeout_s = turn, turn / 2, timeout_s
        self.recent: deque = deque(maxlen=self.SMOOTH_FRAMES)
        self.calibration: deque = deque(maxlen=self.BASELINE_FRAMES)
        self.baseline: float | None = None
        self.step, self.phase, self.since = 0, "calibrating", 0.0

    def _state(self, phase: str, hint: str | None, partial: float = 0.0) -> ChallengeState:
        direction = self.directions[self.step] if phase == "turn" else None
        n = len(self.directions)
        return ChallengeState(phase, hint, direction, self.step, n, round(min(1.0, (self.step + partial) / n), 2))

    def update(self, a: float, now: float) -> ChallengeState:
        self.recent.append(a)
        if self.baseline is None:
            # Position de face : mesurée sur quelques images d'une tête stable.
            self.calibration.append(a)
            if len(self.calibration) == self.BASELINE_FRAMES and \
                    max(self.calibration) - min(self.calibration) < self.center:
                self.baseline = float(np.median(self.calibration))
                self.phase, self.since = "wait", now
            return self._state("calibrating", HINT_LOOK)

        offset = float(np.median(self.recent)) - self.baseline
        if self.phase == "center":
            if abs(offset) < self.center:
                self.phase, self.since = "wait", now
            return self._state("center", HINT_CENTER)
        if self.phase == "wait":
            if abs(offset) >= self.turn:            # la tête a tourné avant la consigne
                return self._state("failed", None)
            if abs(offset) >= self.center:          # pas encore stable : l'attente recommence
                self.since = now
            if now - self.since < self.waits[self.step]:
                return self._state("wait", HINT_LOOK)
            self.phase, self.since = "turn", now
        # phase « turn »
        direction = self.directions[self.step]
        toward = offset * _TURN_SIGN[direction]
        if toward >= self.turn:
            self.step += 1
            if self.step == len(self.directions):
                self.phase = "done"
                return self._state("done", None)
            self.phase = "center"
            return self._state("center", HINT_CENTER)
        if -toward >= self.turn:                    # mauvais côté
            return self._state("failed", None)
        if now - self.since > self.timeout_s:
            return self._state("timeout", None)
        return self._state("turn", HINT_TURN.format(direction), partial=max(0.0, toward) / self.turn)


class ChallengeGuard:
    """Échecs du défi par identité, PARTAGÉS par toutes les caméras (web : un seul
    objet pour tous les scanners). Au-delà de `max_failures` échecs en `window_s`,
    l'identité ne peut plus être validée jusqu'à ce que les échecs vieillissent."""

    def __init__(self, max_failures: int = config.LIVENESS_LOCKOUT_FAILURES,
                 window_s: float = config.LIVENESS_LOCKOUT_MINUTES * 60):
        self.max_failures, self.window_s = max_failures, window_s
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        recent = [t for t in self._failures.get(key, []) if now - t < self.window_s]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def record_failure(self, key: str, now: float):
        with self._lock:
            self._failures[key] = [*self._recent(key, now), now]

    def locked(self, key: str, now: float) -> bool:
        with self._lock:
            return len(self._recent(key, now)) >= self.max_failures


_track_ids = itertools.count(1)


@dataclass
class Track:
    centroid: tuple
    size: float
    history: deque
    live_scores: deque        # scores du modèle de vivacité (si chargé)
    id: int = field(default_factory=lambda: next(_track_ids))
    missed: int = 0
    evidence_for: str | None = None   # identité pour laquelle les preuves de vivacité ont été accumulées
    live_confirmed: bool = False      # défi réussi pour cette identité, sur cette piste
    challenge: HeadTurnChallenge | None = None
    challenge_failures: int = 0
    challenge_spoof: bool = False     # trop d'échecs sur cette piste : fraude jusqu'à sa fin


class FaceTracker:
    def __init__(
        self,
        smoothing: int = config.SMOOTHING,
        liveness: bool = config.LIVENESS_ENABLED,
        max_missed: int = 5,
        min_votes: int = 3,
        live_window: int = config.LIVENESS_WINDOW,
        spoof_threshold: float = config.LIVENESS_SPOOF_THRESHOLD,
        challenge_steps: int = config.LIVENESS_CHALLENGE_STEPS,
        challenge_turn: float = config.LIVENESS_CHALLENGE_TURN,
        challenge_timeout_s: float = config.LIVENESS_CHALLENGE_TIMEOUT,
        max_challenge_failures: int = config.LIVENESS_CHALLENGE_MAX_FAILURES,
        guard: ChallengeGuard | None = None,
        rng=None,
    ):
        self.smoothing = max(1, smoothing)
        self.liveness = liveness
        self.max_missed = max_missed
        self.min_votes = min_votes
        self.live_window = max(1, live_window)
        self.spoof_threshold = spoof_threshold
        self.challenge_steps = challenge_steps
        self.challenge_turn = challenge_turn
        self.challenge_timeout_s = challenge_timeout_s
        self.max_challenge_failures = max(1, max_challenge_failures)
        # Partagé entre caméras si fourni (web) ; sinon propre à ce tracker (script webcam).
        self.guard = guard or ChallengeGuard()
        self.rng = rng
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

    def update(self, detections: list[dict], now: float | None = None) -> list[dict]:
        """detections : sortie de FaceEngine.analyze(). Retourne les mêmes dicts
        enrichis de l'identité lissée et du statut de vivacité. `now` : horloge en
        secondes (time.monotonic par défaut ; imposée par les tests)."""
        now = time.monotonic() if now is None else now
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
                track = Track(centroid, size, deque(maxlen=self.smoothing), deque(maxlen=self.live_window))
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
                track.live_scores.clear()
                track.live_confirmed = False
                track.challenge, track.challenge_failures, track.challenge_spoof = None, 0, False
                track.evidence_for = identity
            coords = parallax_coords(det["kps"])
            # Score absent si le visage est trop près du bord : on attend une image exploitable.
            if det.get("live_score") is not None:
                track.live_scores.append(det["live_score"])

            known = identity not in (config.UNKNOWN_LABEL, config.SPOOF_LABEL)
            liveness, progress, live_score, hint, direction = self._liveness(
                track, None if coords is None else coords[0], (person_id or identity) if known else None, now)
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
                # 0 -> 1 : part du défi déjà réussie
                "liveness_progress": progress,
                # consigne à afficher (défi en cours), None une fois la décision prise
                "liveness_hint": hint,
                # côté demandé en ce moment (« gauche » / « droite », du point de vue de
                # la personne) : l'interface affiche la flèche du bon côté de l'écran
                "challenge_direction": direction,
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

    def _liveness(self, track: Track, a: float | None, key: str | None, now: float):
        """(statut, progression 0-1, médiane du modèle, consigne, côté demandé).
        `a` : position du nez sur cette image (None si points dégénérés) ; `key` :
        identité connue (None pour un inconnu : pas de défi, il ne sera pas pointé)."""
        if not self.liveness:
            return DISABLED, 1.0, None, None, None
        live_score = round(float(np.median(track.live_scores)), 4) if track.live_scores else None
        # Veto du modèle, même après validation : seulement sur une fenêtre complète
        # (une image isolée n'est pas fiable).
        if len(track.live_scores) >= self.live_window and live_score < self.spoof_threshold:
            track.live_confirmed = False
            return SPOOF, 1.0, live_score, None, None
        if track.challenge_spoof:
            return SPOOF, 1.0, live_score, None, None
        if track.live_confirmed:
            return LIVE, 1.0, live_score, None, None
        if key is None:
            return PENDING, 0.0, live_score, None, None
        if self.guard.locked(key, now):
            track.challenge = None          # au déblocage, nouveau défi depuis le début
            return PENDING, 0.0, live_score, HINT_LOCKED, None
        if track.challenge is None:
            track.challenge = HeadTurnChallenge(self.challenge_steps, self.challenge_turn,
                                                self.challenge_timeout_s, self.rng)
        if a is None:                       # image inexploitable : on garde la dernière consigne
            return PENDING, 0.0, live_score, HINT_LOOK, None
        state = track.challenge.update(a, now)
        if state.phase == "done":
            track.live_confirmed, track.challenge = True, None
            return LIVE, 1.0, live_score, None, None
        if state.phase == "failed":
            track.challenge_failures += 1
            self.guard.record_failure(key, now)
            track.challenge = None
            if track.challenge_failures >= self.max_challenge_failures:
                track.challenge_spoof = True
                return SPOOF, 1.0, live_score, None, None
            return PENDING, 0.0, live_score, HINT_LOOK, None
        if state.phase == "timeout":        # personne inactive : nouveau défi, sans pénalité
            track.challenge = None
            return PENDING, 0.0, live_score, HINT_LOOK, None
        return PENDING, state.progress, live_score, state.hint, state.direction

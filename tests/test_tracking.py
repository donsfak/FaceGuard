from core import config
from core.tracking import FaceTracker

KPS = [[130, 140], [170, 140], [150, 170], [135, 195], [165, 195]]


def detection(kps=KPS):
    return {"box": [100, 100, 200, 220], "kps": kps, "identity": "alice", "similarity": 0.8, "det_score": 0.9}


def test_photo_immobile_signalee_comme_fraude():
    tracker = FaceTracker(smoothing=5, liveness=True, liveness_var_threshold=1e-4)
    for _ in range(5):
        result = tracker.update([detection()])[0]
    assert result["identity"] == config.SPOOF_LABEL
    assert result["raw_identity"] == "alice"
    assert not result["confirmed"]


def test_visage_vivant_confirme():
    tracker = FaceTracker(smoothing=5, liveness=True, liveness_var_threshold=1e-4, min_votes=3)
    for i in range(5):
        nose_y = 165 + 4 * (i % 2)            # micro-mouvements : le ratio nez/yeux varie
        kps = [KPS[0], KPS[1], [150, nose_y], KPS[3], KPS[4]]
        result = tracker.update([detection(kps)])[0]
    assert result["liveness"] == "VIVANT"
    assert result["confirmed"]

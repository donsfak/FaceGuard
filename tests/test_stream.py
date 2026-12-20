import pytest

from engine import stream
from engine.attendance import SPOOF_STATUS, AttendanceGate


@pytest.fixture
def written(monkeypatch):
    calls = []
    monkeypatch.setattr(stream, "gate", AttendanceGate(window_seconds=1800))
    monkeypatch.setattr(stream._db_pool, "submit", lambda fn, *args: calls.append(args))
    return calls


def result(**kw):
    base = {"identity": "alice", "raw_identity": "alice", "liveness": "VIVANT", "similarity": 0.8,
            "confirmed": True, "track_id": 1}
    return {**base, **kw}


def test_pointage_unique_pendant_la_fenetre(written):
    assert stream._log_if_needed(result())
    assert not stream._log_if_needed(result())
    assert written == [("alice", "VIVANT", 0.8)]


def test_fraude_enregistree_une_fois_par_piste(written):
    spoof = result(identity="FRAUDE DETECTEE", liveness=SPOOF_STATUS, confirmed=False, track_id=9)
    assert not stream._log_if_needed(spoof)       # pas affiché comme un pointage dans le scanner
    stream._log_if_needed(spoof)
    assert written == [("alice", SPOOF_STATUS, 0.8)]


def test_visage_non_confirme_jamais_pointe(written):
    assert not stream._log_if_needed(result(confirmed=False, liveness="Analyse..."))
    assert written == []

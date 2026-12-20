import pytest

from core.attendance import SPOOF_STATUS, AttendanceGate
from engine import stream

REPO = object()


@pytest.fixture
def written(monkeypatch):
    calls = []
    monkeypatch.setattr(stream, "gate", AttendanceGate(window_seconds=1800))
    monkeypatch.setattr(stream._db_pool, "submit", lambda fn, repo, *args: calls.append(args))
    return calls


def result(**kw):
    base = {"identity": "alice", "raw_identity": "alice", "person_id": "id-alice", "raw_person_id": "id-alice",
            "liveness": "VIVANT", "similarity": 0.8, "confirmed": True, "track_id": 1}
    return {**base, **kw}


def test_pointage_unique_pendant_la_fenetre(written):
    assert stream._log_if_needed(result(), REPO)
    assert not stream._log_if_needed(result(), REPO)
    assert written == [("alice", "VIVANT", 0.8, "id-alice")]


def test_fenetre_par_personne_et_non_par_nom(written):
    # Deux personnes homonymes à la casse près n'existent plus, mais un renommage
    # pendant la fenêtre ne doit pas re-pointer la même personne.
    assert stream._log_if_needed(result(), REPO)
    assert not stream._log_if_needed(result(identity="Alice K."), REPO)


def test_fraude_enregistree_une_fois_par_piste(written):
    spoof = result(identity="FRAUDE DETECTEE", person_id=None, liveness=SPOOF_STATUS, confirmed=False, track_id=9)
    assert not stream._log_if_needed(spoof, REPO)       # pas affiché comme un pointage dans le scanner
    stream._log_if_needed(spoof, REPO)
    assert written == [("alice", SPOOF_STATUS, 0.8, "id-alice")]


def test_visage_non_confirme_jamais_pointe(written):
    assert not stream._log_if_needed(result(confirmed=False, liveness="Analyse..."), REPO)
    assert written == []

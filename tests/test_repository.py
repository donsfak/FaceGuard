from datetime import datetime, timezone

import numpy as np
from conftest import FakeSupabase, unit

from database.crud import Repository


def person(store, name="Kadi"):
    return store.add_embeddings(name, [unit(np.random.default_rng(0).normal(size=512))], source="test")


def test_sans_supabase_tout_reste_en_local(store):
    repo = Repository(store, None)
    repo.record("Kadi", "VIVANT", 0.8)
    logs, source = repo.recent()
    assert source == "Base locale" and logs[0]["user_name"] == "Kadi"


def test_pointage_envoye_avec_la_personne(store):
    sb, p = FakeSupabase(), person(store)
    repo = Repository(store, sb)
    repo.record("Kadi", "VIVANT", 0.8, person_id=p.id)
    assert sb.tables["persons"][p.id]["display_name"] == "Kadi"
    assert sb.tables["attendance_logs"][0]["person_id"] == p.id
    assert "vector" not in str(sb.tables)                         # aucune donnée biométrique envoyée
    assert store.unsynced_attendance() == []


def test_coupure_reseau_puis_rattrapage(store):
    sb, p = FakeSupabase(fail=True), person(store)
    repo = Repository(store, sb)
    repo.record("Kadi", "VIVANT", 0.8, person_id=p.id)
    repo.record("Kadi", "SPOOF (Photo)", 0.4, person_id=p.id)
    assert len(store.unsynced_attendance()) == 2                  # rien de perdu
    logs, source = repo.recent()
    assert source == "Base locale" and len(logs) == 2             # le tableau de bord continue
    sb.fail = False
    assert repo.sync() == 2
    assert len(sb.tables["attendance_logs"]) == 2 and store.unsynced_attendance() == []


def test_ancien_schema_supabase_toujours_utilisable(store):
    sb, p = FakeSupabase(legacy=True), person(store)
    repo = Repository(store, sb)
    repo.record("Kadi", "VIVANT", 0.8, person_id=p.id)
    assert repo.legacy_schema
    assert sb.tables["attendance_logs"] == [{"timestamp": sb.tables["attendance_logs"][0]["timestamp"],
                                             "user_name": "Kadi", "liveness_status": "VIVANT",
                                             "confidence_score": 0.8}]


def test_lecture_depuis_supabase(store):
    sb = FakeSupabase()
    repo = Repository(store, sb)
    repo.record("Kadi", "VIVANT", 0.8)
    assert repo.recent()[1] == "Supabase"
    assert len(repo.since(datetime(2000, 1, 1, tzinfo=timezone.utc))) == 1

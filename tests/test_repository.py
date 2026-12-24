from datetime import UTC, datetime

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
    assert len(repo.since(datetime(2000, 1, 1, tzinfo=UTC))) == 1


def test_erreur_rls_n_est_pas_un_ancien_schema(store):
    # Avec la clé « anon », PostgREST répond « ... policy for table "persons" » :
    # ce n'est pas une table absente, le diagnostic doit parler de RLS.
    class RlsSupabase(FakeSupabase):
        def table(self, name):
            q = super().table(name)

            def refuse():
                raise RuntimeError('42501 new row violates row-level security policy for table "persons"')
            q.execute = refuse
            return q

    from database import client as db_client

    repo = Repository(store, RlsSupabase())
    repo.record("Kadi", "VIVANT", 0.8, person_id=person(store).id)
    assert not repo.legacy_schema
    assert "RLS" in db_client.STATUS
    assert len(store.unsynced_attendance()) == 1


def test_synchronisation_periodique_apres_coupure(store):
    import time

    sb, p = FakeSupabase(fail=True), person(store)
    repo = Repository(store, sb)
    repo.record("Kadi", "VIVANT", 0.8, person_id=p.id)       # Supabase coupé : reste en local
    sb.fail = False                                          # le réseau revient, aucun nouveau pointage
    stop = repo.start_background_sync(interval_s=0.05)
    try:
        # Délai large : sur une machine de CI chargée, le thread de synchronisation peut
        # démarrer tard (la boucle s'arrête dès que le pointage est envoyé). Horloge
        # monotone : un réglage de l'heure système ne raccourcit pas l'attente.
        deadline = time.monotonic() + 10
        while store.unsynced_attendance() and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        stop.set()
    assert store.unsynced_attendance() == [] and len(sb.tables["attendance_logs"]) == 1

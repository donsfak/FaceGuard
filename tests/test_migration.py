import numpy as np
from conftest import unit

from core.migration import import_csv_logs, migrate_if_needed


def test_migration_npz_et_csv(store, tmp_path):
    rng = np.random.default_rng(0)
    npz = tmp_path / "encodings_arcface.npz"
    names = ["falibeta", "Falibeta", "kadi", "kadi"]
    np.savez_compressed(npz, encodings=np.stack([unit(rng.normal(size=512)) for _ in names]), names=np.array(names))
    csv = tmp_path / "recognition_log.csv"
    csv.write_text("timestamp,user_name,liveness_status,confidence_score\n"
                   "2026-09-30T10:23:55+00:00,falibeta,VIVANT,0.85\n"
                   "2026-08-20T11:03:28,kadi,VIVANT,0.7\n", encoding="utf-8")

    assert migrate_if_needed(store, npz, csv)
    persons = {p.display_name.lower(): p for p in store.list_persons()}
    assert persons["falibeta"].embeddings == 2                  # 'Falibeta' et 'falibeta' fusionnés
    assert persons["kadi"].embeddings == 2
    logs = store.recent_attendance()
    assert {r["person_id"] for r in logs} == {persons["falibeta"].id, persons["kadi"].id}
    assert all(r["timestamp"].endswith("+00:00") for r in logs)   # heure locale convertie en UTC
    assert store.unsynced_attendance() == []                     # déjà dans Supabase : pas renvoyés

    assert not migrate_if_needed(store, npz, csv)               # une seule fois


def test_ancien_format_dlib_ignore(store, tmp_path):
    csv = tmp_path / "ancien.csv"
    csv.write_text("timestamp,nom,distance\n2026-08-20T11:03:28,falibeta,0.349\n", encoding="utf-8")
    assert import_csv_logs(store, csv) == 0

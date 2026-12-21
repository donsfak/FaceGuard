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


def test_base_videe_par_l_operateur_n_est_pas_reimportee(store, tmp_path):
    # Bug constaté : toutes les personnes retirées, puis redémarrage -> l'ancien .npz
    # était réimporté silencieusement.
    rng = np.random.default_rng(1)
    npz = tmp_path / "encodings_arcface.npz"
    np.savez_compressed(npz, encodings=np.stack([unit(rng.normal(size=512))]), names=np.array(["kadi"]))
    assert migrate_if_needed(store, npz, tmp_path / "absent.csv")
    for p in store.list_persons(active_only=False):
        store.delete_person(p.id)
    assert store.is_empty()
    assert not migrate_if_needed(store, npz, tmp_path / "absent.csv")
    assert store.is_empty()


def test_base_deja_utilisee_avant_le_marqueur(store, tmp_path):
    # Base migrée par une version sans marqueur, puis vidée : des pointages existent.
    rng = np.random.default_rng(2)
    npz = tmp_path / "encodings_arcface.npz"
    np.savez_compressed(npz, encodings=np.stack([unit(rng.normal(size=512))]), names=np.array(["kadi"]))
    store.add_attendance("kadi", "VIVANT", 0.9)
    assert not migrate_if_needed(store, npz, tmp_path / "absent.csv")


def test_ancien_format_dlib_ignore(store, tmp_path):
    csv = tmp_path / "ancien.csv"
    csv.write_text("timestamp,nom,distance\n2026-08-20T11:03:28,falibeta,0.349\n", encoding="utf-8")
    assert import_csv_logs(store, csv) == 0

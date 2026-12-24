import os
import sqlite3
import stat
import threading
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from conftest import unit

from core.store import LocalStore, NameTaken, backup_before_rebuild


def vec(seed):
    return unit(np.random.default_rng(seed).normal(size=512))


def test_nom_unique_insensible_a_la_casse(store):
    a = store.add_embeddings("Falibeta", [vec(1)], source="test")
    b = store.add_embeddings("falibeta", [vec(2)], source="test")
    assert a.id == b.id and b.display_name == "Falibeta" and b.embeddings == 2


def test_casse_unicode(store):
    a = store.add_embeddings("Élodie", [vec(1)], source="test")
    assert store.add_embeddings("ÉLODIE", [vec(2)], source="test").id == a.id
    assert store.find_by_name("élodie").display_name == "Élodie"


def test_enrolements_simultanes_d_un_meme_nom(store):
    # Avant : deux requêtes parallèles pouvaient créer deux fois la même personne.
    threads = [threading.Thread(target=store.add_embeddings, args=("Kadi", [vec(i)], "test")) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    persons = store.list_persons()
    assert len(persons) == 1 and persons[0].embeddings == 8


def test_galerie_rechargee_a_l_identique(store):
    v = vec(3)
    p = store.add_embeddings("Eslie", [v], source="test")
    vectors, ids, names = store.load_gallery()
    assert ids == [p.id] and names == ["Eslie"]
    np.testing.assert_allclose(vectors[0], v, rtol=1e-6)


def test_suppression_en_cascade_et_pointages_conserves(store):
    p = store.add_embeddings("Oyetola", [vec(4), vec(5)], source="test")
    store.add_attendance("Oyetola", "VIVANT", 0.9, person_id=p.id)
    assert store.delete_person(p.id) == 2
    assert store.load_gallery()[1] == []
    logs = store.recent_attendance()
    assert logs[0]["user_name"] == "Oyetola" and logs[0]["person_id"] is None


def test_renommage_conflit(store):
    a = store.add_embeddings("Delphine", [vec(6)], source="test")
    store.add_embeddings("Tchoupi", [vec(7)], source="test")
    with pytest.raises(NameTaken):
        store.rename_person(a.id, "tchoupi")
    assert store.rename_person(a.id, "DELPHINE").display_name == "DELPHINE"   # sa propre casse : autorisé


def test_reencodage_garde_les_identifiants(store):
    a = store.add_embeddings("Aicha", [vec(8)], source="web")
    old = store.add_embeddings("Gio", [vec(9)], source="web")
    store.replace_all_embeddings(["aicha", "aicha", "Nouveau"], np.stack([vec(10), vec(11), vec(12)]), "dataset")
    assert store.find_by_name("Aicha").id == a.id and store.find_by_name("Aicha").embeddings == 2
    assert store.get_person(old.id).embeddings == 0                       # absent du dataset
    assert [p.display_name for p in store.list_persons()] == ["Aicha", "Nouveau"]


def test_miniature_absente_memorisee_puis_reessayee(store):
    p = store.add_embeddings("Kadi", [vec(14)], source="test")
    store.set_thumbnail(p.id, b"")                        # recherche faite, aucun visage
    assert store.get_thumbnail(p.id) == b"" and not store.get_person(p.id).has_thumbnail
    store.add_embeddings("Kadi", [vec(15)], source="test")
    assert store.get_thumbnail(p.id) is None              # nouvelles photos : on réessaiera
    store.set_thumbnail(p.id, b"jpeg")
    store.add_embeddings("Kadi", [vec(16)], source="test")
    assert store.get_thumbnail(p.id) == b"jpeg"           # une vraie miniature est gardée


def test_file_d_attente_des_pointages(store):
    r1 = store.add_attendance("Kadi", "VIVANT", 0.8)
    store.add_attendance("Kadi", "VIVANT", 0.8, synced=True)
    assert [r["id"] for r in store.unsynced_attendance()] == [r1["id"]]
    store.mark_synced([r1["id"]])
    assert store.unsynced_attendance() == []


def test_sauvegarde(store, tmp_path):
    store.add_embeddings("Kadi", [vec(13)], source="test")
    backup = backup_before_rebuild(store)
    if os.name == "posix":
        assert backup.stat().st_mode & 0o777 == 0o600       # biométrie : lisible par le seul compte
    copy = LocalStore(backup)
    assert copy.find_by_name("kadi") is not None
    copy.close()


def test_schema_contraintes(store):
    with pytest.raises(sqlite3.IntegrityError):    # clé étrangère active
        store._conn.execute("INSERT INTO embeddings (person_id, vector, source, created_at) VALUES ('x', x'00', 't', 't')")


def test_purge_des_pointages_anciens(store):
    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    store.add_attendance("vieux", "VIVANT", 0.9, timestamp=(now - timedelta(days=91)).isoformat(timespec="seconds"))
    store.add_attendance("non envoyé", "VIVANT", 0.9, timestamp=(now - timedelta(days=95)).isoformat(timespec="seconds"))
    store.add_attendance("récent", "VIVANT", 0.9, timestamp=(now - timedelta(days=89)).isoformat(timespec="seconds"))
    assert store.purge_attendance_before(now - timedelta(days=90)) == 2
    assert [r["user_name"] for r in store.recent_attendance()] == ["récent"]
    assert [r["user_name"] for r in store.unsynced_attendance()] == ["récent"]


def test_journal_d_audit(store):
    store.add_audit("admin", "rename", ip="127.0.0.1", target_id="p1", detail="a -> b")
    store.add_audit("?", "login_failed", ip="10.0.0.2")
    entries = store.recent_audit()
    assert [e["action"] for e in entries] == ["login_failed", "rename"]          # plus récent d'abord
    assert entries[1]["detail"] == "a -> b" and entries[1]["actor"] == "admin"
    assert store.purge_audit_before(datetime.now(UTC) + timedelta(seconds=5)) == 2
    assert store.recent_audit() == []


def test_fichier_reserve_au_proprietaire_et_effacement_reel(tmp_path):
    path = tmp_path / "base.sqlite3"
    s = LocalStore(path)
    try:
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        assert s._query("PRAGMA secure_delete")[0][0] == 1
        marker = np.full(512, 0.0625, dtype=np.float32)            # motif d'octets facile à retrouver
        p = s.add_embeddings("Effacée", [marker], source="test")
        s.delete_person(p.id)
    finally:
        s.close()
    # secure_delete : l'embedding supprimé ne traîne plus dans les pages libres du fichier.
    assert marker.tobytes()[:64] not in path.read_bytes()

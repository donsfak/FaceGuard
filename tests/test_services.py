"""Services métier testés sans HTTP (c'est l'intérêt de les avoir sortis des routes)."""

import pytest

from services.errors import Conflict, InvalidInput, NotFound
from services.people import PeopleService


@pytest.fixture
def people(engine):
    from database.crud import Repository

    return PeopleService(engine, Repository(engine.store, None))


def test_renommage_et_erreurs_metier(people, store):
    alice = store.find_by_name("alice").id
    assert people.rename(alice, "  Alice   K. ")["name"] == "Alice K."
    with pytest.raises(Conflict):
        people.rename(alice, "BOB")
    with pytest.raises(InvalidInput):
        people.rename(alice, "../etc")
    with pytest.raises(NotFound):
        people.rename("inexistant", "Zoé")


def test_retrait(people, store):
    bob = store.find_by_name("bob").id
    assert "retiré" in people.delete(bob)["message"]
    with pytest.raises(NotFound):
        people.delete(bob)


def test_erreur_metier_devient_reponse_http():
    err = InvalidInput({"message": "Pas de relief", "rejected": []})
    assert err.status_code == 400 and err.detail["message"] == "Pas de relief"
    assert Conflict("x").status_code == 409 and NotFound("x").status_code == 404


def test_retrait_efface_les_photos(people, store):
    from core import config

    folder = config.DATASET_DIR / "alice"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "alice_web_1.jpg").write_bytes(b"jpeg")
    alice = store.find_by_name("alice").id
    result = people.delete(alice)
    assert result["name"] == "alice" and "effacées" in result["message"]
    assert not folder.exists()
    assert not (config.ROOT_DIR / "dataset_archive").exists()
    assert store.get_person(alice) is None


def _retention(store, supabase=None, **days):
    from database.crud import Repository
    from services.retention import RetentionService

    return RetentionService(store, Repository(store, supabase), **days)


def _old_and_recent(store, now):
    from datetime import timedelta

    for name, age in (("vieux", 100), ("récent", 10)):
        store.add_attendance(name, "VIVANT", 0.9, timestamp=(now - timedelta(days=age)).isoformat(timespec="seconds"))


def test_duree_de_conservation_local_et_supabase(store):
    from datetime import datetime, timezone

    from conftest import FakeSupabase

    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    supabase = FakeSupabase()
    _old_and_recent(store, now)
    repo_service = _retention(store, supabase, attendance_days=90, audit_days=365)
    repo_service.repo.sync()
    assert len(supabase.tables["attendance_logs"]) == 2
    store.add_audit("admin", "delete")
    report = repo_service.purge(now)
    assert report == {"attendance": 1, "audit": 0, "supabase_ok": True}
    assert [r["user_name"] for r in store.recent_attendance()] == ["récent"]
    assert [r["user_name"] for r in supabase.tables["attendance_logs"]] == ["récent"]
    assert len(store.recent_audit()) == 1


def test_duree_de_conservation_supabase_injoignable(store):
    from datetime import datetime, timezone

    from conftest import FakeSupabase

    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    _old_and_recent(store, now)
    report = _retention(store, FakeSupabase(fail=True), attendance_days=90).purge(now)
    assert report["attendance"] == 1 and report["supabase_ok"] is False      # le local est quand même purgé


def test_duree_de_conservation_desactivee(store):
    from datetime import datetime, timezone

    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    _old_and_recent(store, now)
    store.add_audit("admin", "delete")
    assert _retention(store, attendance_days=0, audit_days=0).purge(now) == {
        "attendance": 0, "audit": 0, "supabase_ok": True}
    assert len(store.recent_attendance()) == 2

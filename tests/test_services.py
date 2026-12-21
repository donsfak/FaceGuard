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

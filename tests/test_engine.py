import numpy as np
import pytest
from conftest import FakeFace, unit

from core import config
from core.engine import choose_consistent_faces, normalize_name


@pytest.mark.parametrize("raw, expected", [("  Jean   Kouadio ", "Jean Kouadio"), ("N'Guessan", "N'Guessan"),
                                           ("Alice K.", "Alice K"), ("Jean . ", "Jean")])
def test_normalize_name_nettoie(raw, expected):
    assert normalize_name(raw) == expected


@pytest.mark.parametrize("raw", ["", "../etc", ".cache", "a/b", "x" * 51, "Inconnu", "fraude detectee", "..."])
def test_normalize_name_refuse(raw):
    with pytest.raises(ValueError):
        normalize_name(raw)


def test_identify_reconnait_et_rejette(engine, base_vectors):
    name, sim = engine.identify(base_vectors["alice"])
    assert name == "alice" and sim > 0.9
    stranger = unit(np.random.default_rng(42).normal(size=512))
    assert engine.identify(stranger)[0] == config.UNKNOWN_LABEL


def test_identify_renvoie_l_identifiant(engine, store, base_vectors):
    m = engine.match(base_vectors["bob"])
    assert m.person_id == store.find_by_name("bob").id and m.name == "bob"
    assert engine.analyze(None) == []                       # le faux détecteur ne voit personne


def test_ajout_renommage_suppression(engine, store):
    carla = engine.add_person("carla", [unit(np.random.default_rng(3).normal(size=512))] * 3)
    assert engine.names.count("carla") == 3
    # Même personne à la casse près : complète le profil au lieu d'en créer un second.
    assert engine.add_person("Carla", [unit(np.random.default_rng(4).normal(size=512))]).id == carla.id
    renamed = engine.rename_person(carla.id, "Carla Kouassi")
    assert renamed.id == carla.id and engine.names.count("Carla Kouassi") == 4
    with pytest.raises(ValueError):
        engine.rename_person(carla.id, "alice")              # nom déjà pris
    assert engine.remove_person(carla.id) == 4
    assert "Carla Kouassi" not in engine.names and store.get_person(carla.id) is None


def test_galerie_en_memoire_pour_l_evaluation(base_vectors):
    from conftest import FakeFaceApp

    from core.engine import FaceEngine

    eng = FaceEngine(face_app=FakeFaceApp())                 # sans stockage, comme src/04_evaluate.py
    eng.set_gallery(np.stack(list(base_vectors.values())), list(base_vectors))
    assert eng.identify(base_vectors["alice"])[0] == "alice"
    with pytest.raises(RuntimeError):
        eng.add_person("carla", [base_vectors["alice"]])


def test_visage_intrus_ecarte_a_l_enrolement(base_vectors):
    rng = np.random.default_rng(5)
    alice = [FakeFace(base_vectors["alice"] + 0.01 * rng.normal(size=512)) for _ in range(5)]
    # Sur la 3e photo, Bob est au premier plan (plus grand) et Alice derrière.
    intruder = FakeFace(base_vectors["bob"], bbox=(0, 0, 400, 400))
    faces_per_image = [[f] for f in alice]
    faces_per_image[2] = [intruder, alice[2]]
    chosen, _ = choose_consistent_faces(faces_per_image)
    assert all(c is not None for c in chosen)
    assert float(chosen[2] @ base_vectors["alice"]) > 0.9   # c'est bien Alice qui est retenue

import numpy as np
import pytest
from conftest import FakeFace, unit

from core import config
from core.engine import choose_consistent_faces, normalize_name


@pytest.mark.parametrize("raw, expected", [("  Jean   Kouadio ", "Jean Kouadio"), ("N'Guessan", "N'Guessan")])
def test_normalize_name_nettoie(raw, expected):
    assert normalize_name(raw) == expected


@pytest.mark.parametrize("raw", ["", "../etc", ".cache", "a/b", "x" * 51, "Inconnu", "fraude detectee"])
def test_normalize_name_refuse(raw):
    with pytest.raises(ValueError):
        normalize_name(raw)


def test_identify_reconnait_et_rejette(engine, base_vectors):
    name, sim = engine.identify(base_vectors["alice"])
    assert name == "alice" and sim > 0.9
    stranger = unit(np.random.default_rng(42).normal(size=512))
    assert engine.identify(stranger)[0] == config.UNKNOWN_LABEL


def test_ajout_suppression_et_sauvegarde(engine, base_vectors):
    engine.add_person("carla", [unit(np.random.default_rng(3).normal(size=512))] * 3)
    assert engine.people()["carla"] == 3
    engine.reload()                                   # relu depuis le .npz écrit sur disque
    assert engine.people() == {"alice": 5, "bob": 5, "carla": 3}
    assert engine.remove_person("carla") == 3
    assert "carla" not in engine.people()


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

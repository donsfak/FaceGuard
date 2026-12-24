"""Environnement de test isolé : dossiers temporaires, pas de Supabase, pas de
vrai modèle InsightFace. Les variables sont posées AVANT l'import de core.config
(lu une seule fois, à l'import)."""

import os
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pytest

_TMP = Path(tempfile.mkdtemp(prefix="faceguard-tests-"))
os.environ.update({
    "FACE_DATASET_DIR": str(_TMP / "dataset"),
    "FACE_MODELS_DIR": str(_TMP / "models"),
    "FACE_DOCS_DIR": str(_TMP / "docs"),
    "FACE_TIMEZONE": "Europe/Paris",
    "FACEGUARD_ADMIN_PASSWORD": "mot-de-passe-de-test",
    "FACEGUARD_VIEWER_PASSWORD": "lecteur-de-test-assez-long",
    "FACEGUARD_SECRET_KEY": "cle-de-test",
    # Vides (et non absentes) : load_dotenv ne les remplace donc pas par web/.env.
    "SUPABASE_URL": "",
    "SUPABASE_KEY": "",
})


@pytest.fixture(autouse=True)
def dataset_vide():
    """Chaque test part d'un dossier dataset/ vide. Partagé par toute la session, il
    gardait les dossiers créés par les tests précédents (enrôlements, renommages) :
    le résultat d'un test pouvait dépendre de l'ordre d'exécution."""
    shutil.rmtree(_TMP / "dataset", ignore_errors=True)


def unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


class FakeFace:
    """Imite un objet Face d'insightface : bbox, kps, score, embedding normalisé."""

    def __init__(self, embedding, bbox=(100, 100, 200, 220), det_score=0.9):
        self.normed_embedding = unit(embedding)
        self.bbox = np.asarray(bbox, dtype=np.float32)
        self.kps = np.array([[130, 140], [170, 140], [150, 170], [135, 195], [165, 195]], dtype=np.float32)
        self.det_score = det_score


class FakeFaceApp:
    """Détecteur factice : renvoie toujours les visages qu'on lui donne."""

    def __init__(self, faces=()):
        self.faces = list(faces)

    def get(self, image):
        return list(self.faces)


@pytest.fixture
def base_vectors():
    rng = np.random.default_rng(0)
    return {name: unit(rng.normal(size=512)) for name in ("alice", "bob")}


@pytest.fixture
def store(tmp_path):
    from core.store import LocalStore

    s = LocalStore(tmp_path / "faceguard.sqlite3")
    yield s
    s.close()


@pytest.fixture
def engine(base_vectors, store):
    """Moteur avec une base locale contenant alice et bob (5 embeddings chacun)."""
    from core.engine import FaceEngine

    rng = np.random.default_rng(1)
    for name, vec in base_vectors.items():
        store.add_embeddings(name, [unit(vec + 0.01 * rng.normal(size=512)) for _ in range(5)], source="test")
    return FaceEngine(store, face_app=FakeFaceApp())


class FakeSupabase:
    """Imite le client supabase-py (table().insert().execute()...) et peut simuler une panne."""

    def __init__(self, fail=False, legacy=False):
        self.fail, self.legacy = fail, legacy
        self.tables = {"persons": {}, "attendance_logs": []}

    def table(self, name):
        return _FakeQuery(self, name)


class _FakeQuery:
    def __init__(self, db, name):
        self.db, self.name, self.op, self.payload, self.filters = db, name, "select", None, []

    def insert(self, rows):
        self.op, self.payload = "insert", rows if isinstance(rows, list) else [rows]
        return self

    def upsert(self, rows):
        self.op, self.payload = "upsert", rows
        return self

    def delete(self):
        self.op = "delete"
        return self

    def select(self, *_):
        return self

    def eq(self, col, val):
        self.filters.append((col, val))
        return self

    def gte(self, *_):
        return self

    def lt(self, col, val):
        self.filters.append((col, ("<", val)))
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def execute(self):
        if self.db.fail:
            raise ConnectionError("réseau coupé")
        if self.db.legacy and (self.name == "persons" or any("person_id" in r for r in self.payload or [])):
            raise RuntimeError("PGRST205 relation persons does not exist")
        if self.name == "persons":
            if self.op == "upsert":
                self.db.tables["persons"].update({r["id"]: r for r in self.payload})
            elif self.op == "delete":
                for _, val in self.filters:
                    self.db.tables["persons"].pop(val, None)
            return type("R", (), {"data": list(self.db.tables["persons"].values())})()
        if self.op == "insert":
            self.db.tables["attendance_logs"].extend(self.payload)
        elif self.op == "delete":
            for col, (_, val) in self.filters:
                self.db.tables["attendance_logs"] = [r for r in self.db.tables["attendance_logs"] if r[col] >= val]
        return type("R", (), {"data": list(reversed(self.db.tables["attendance_logs"]))})()

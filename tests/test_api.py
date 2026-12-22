import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ORIGIN = {"origin": "http://testserver"}
PASSWORD = "mot-de-passe-de-test"


@pytest.fixture
def supabase():
    from conftest import FakeSupabase

    return FakeSupabase()


@pytest.fixture
def client(engine, store, supabase, tmp_path):
    import app as web_app

    import auth
    from database.crud import Repository

    auth.throttle._failures.clear()
    # TestClient sans « with » : le vrai modèle n'est pas chargé (pas de lifespan).
    web_app.app.state.engine = engine
    web_app.app.state.repo = Repository(store, supabase)
    spa = tmp_path / "spa"
    spa.mkdir()
    (spa / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
    web_app.SPA_DIR = spa
    return TestClient(web_app.app)


def login(client, password=PASSWORD):
    return client.post("/api/session", json={"password": password}, headers=ORIGIN)


def test_api_exige_une_connexion(client, store):
    assert client.get("/api/session").json() == {"authenticated": False, "role": None}
    assert client.get("/api/logs").status_code == 401
    assert client.get("/api/people").status_code == 401
    alice = store.find_by_name("alice").id
    assert client.delete(f"/api/people/{alice}", headers=ORIGIN).status_code == 401
    assert client.get(f"/api/people/{alice}/photo").status_code == 401


def test_interface_publique_sans_donnees(client):
    for path in ("/", "/scanner", "/people", "/login"):
        r = client.get(path)
        assert r.status_code == 200 and "root" in r.text
    assert client.get("/api/inexistant").status_code == 401           # pas l'index.html à la place d'une API


def test_interface_non_compilee(client, tmp_path):
    import app as web_app

    web_app.SPA_DIR = tmp_path / "absent"
    assert client.get("/").status_code == 503


def test_health_public_sans_details(client):
    assert client.get("/health").json() == {"status": "ok"}
    login(client)
    assert client.get("/health").json()["people"] == 2


def test_connexion(client):
    assert login(client, "faux").status_code == 401
    assert login(client).status_code == 204
    assert client.get("/api/session").json() == {"authenticated": True, "role": "admin"}
    assert client.get("/api/logs").json()["stats"]["registered"] == 2
    assert client.get("/api/config").json() == {"min_photos": 8, "max_photos": 10, "enroll_turn": 0.30, "duplicate_sim": 0.55}


def test_trop_d_essais_bloque(client):
    for _ in range(5):
        login(client, "faux")
    assert login(client).status_code == 429


def test_csrf_requete_d_un_autre_site_refusee(client, store):
    login(client)
    alice = store.find_by_name("alice").id
    assert client.delete(f"/api/people/{alice}").status_code == 403                       # sans Origin
    assert client.delete(f"/api/people/{alice}", headers={"origin": "http://pirate.example"}).status_code == 403
    assert client.post("/api/session", json={"password": PASSWORD},
                       headers={"origin": "http://pirate.example"}).status_code == 403   # login CSRF
    r = client.delete(f"/api/people/{alice}", headers=ORIGIN)
    assert r.status_code == 200
    assert store.get_person(alice) is None


def test_liste_des_personnes(client, store):
    login(client)
    alice = store.find_by_name("alice").id
    client.app.state.repo.record("alice", "VIVANT", 0.9, person_id=alice)
    people = {p["name"]: p for p in client.get("/api/people").json()}
    assert set(people) == {"alice", "bob"}
    assert people["alice"]["id"] == alice and people["alice"]["count"] == 5
    assert people["alice"]["last_seen"] is not None and people["bob"]["last_seen"] is None


def test_suppression_personne_inconnue(client):
    login(client)
    assert client.delete("/api/people/inexistant", headers=ORIGIN).status_code == 404


def test_renommage_garde_l_historique(client, store, supabase):
    login(client)
    alice = store.find_by_name("alice").id
    client.app.state.repo.record("alice", "VIVANT", 0.9, person_id=alice)    # pointage avant le renommage
    r = client.post(f"/api/people/{alice}/rename", json={"name": "Alice Kouamé"}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["person_id"] == alice
    assert supabase.tables["persons"][alice]["display_name"] == "Alice Kouamé"
    # Le pointage d'avant le renommage s'affiche sous le nouveau nom.
    data = client.get("/api/logs").json()
    assert data["stats"]["present_today"] == ["Alice Kouamé"]
    assert data["person_ids"]["Alice Kouamé"] == alice


def test_renommage_refuse_un_nom_pris(client, store):
    login(client)
    alice = store.find_by_name("alice").id
    r = client.post(f"/api/people/{alice}/rename", json={"name": "BOB"}, headers=ORIGIN)
    assert r.status_code == 409


def test_renommage_refuse_si_le_dossier_cible_existe(client, store):
    from core import config

    login(client)
    alice = store.find_by_name("alice").id
    (config.DATASET_DIR / "alice").mkdir(parents=True, exist_ok=True)
    (config.DATASET_DIR / "Zoé").mkdir(parents=True, exist_ok=True)       # dossier laissé par un ancien encodage
    r = client.post(f"/api/people/{alice}/rename", json={"name": "Zoé"}, headers=ORIGIN)
    assert r.status_code == 409
    assert store.get_person(alice).display_name == "alice"                # base inchangée
    assert (config.DATASET_DIR / "alice").is_dir()


def test_websocket_refuse_sans_session(client):
    with client.websocket_connect("/ws/detect", headers=ORIGIN) as ws, pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_text()
    assert exc.value.code == 1008


def test_websocket_refuse_depuis_un_autre_site(client):
    login(client)
    headers = {"origin": "http://pirate.example"}
    with client.websocket_connect("/ws/detect", headers=headers) as ws, pytest.raises(WebSocketDisconnect):
        ws.receive_text()


def test_websocket_accepte_si_connecte(client):
    login(client)
    with client.websocket_connect("/ws/detect", headers=ORIGIN) as ws:
        ws.send_text("pas une image")
        assert ws.receive_json()["error"] == "image invalide"


def test_logout(client):
    login(client)
    assert client.delete("/api/session", headers=ORIGIN).status_code == 204
    assert client.get("/api/logs").status_code == 401


def test_enrolement_camera_refuse_une_photo(client, engine, base_vectors):
    import cv2
    import numpy as np
    from conftest import FakeFace
    from test_liveness import FakeLiveness

    login(client)
    img = np.full((480, 640, 3), 128, np.uint8)
    cv2.putText(img, "x" * 30, (20, 240), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)   # texture : pas « floue »
    jpeg = cv2.imencode(".jpg", img)[1].tobytes()
    engine.app.faces = [FakeFace(base_vectors["alice"], bbox=(200, 100, 400, 360))]
    engine.liveness = FakeLiveness({"status": "ok", "live_score": 0.1})
    r = client.post("/api/check-face", files={"file": ("c.jpg", jpeg, "image/jpeg")}, data={"mode": "camera"},
                    headers=ORIGIN)
    assert r.json()["status"] == "spoof"
    # Photo importée : par définition une photo, le contrôle ne s'applique pas.
    r = client.post("/api/check-face", files={"file": ("c.jpg", jpeg, "image/jpeg")}, data={"mode": "import"},
                    headers=ORIGIN)
    assert r.json()["status"] == "ok"


class _TurningFaceApp:
    """Détecteur factice : à chaque image, le même visage dont le nez se décale
    (tête qui tourne) ou reste fixe (photo présentée à la caméra)."""

    def __init__(self, embedding, shifts):
        from conftest import FakeFace

        self.faces = []
        for dx in shifts:
            f = FakeFace(embedding, bbox=(200, 100, 400, 360))
            f.kps = f.kps.copy()
            f.kps[2, 0] += dx          # le nez seul bouge : relief
            self.faces.append(f)
        self.calls = 0

    def get(self, image):
        face = self.faces[self.calls % len(self.faces)]
        self.calls += 1
        return [face]


def _enroll(client, prefix, n=8):
    import cv2
    import numpy as np

    img = np.full((480, 640, 3), 128, np.uint8)
    jpeg = cv2.imencode(".jpg", img)[1].tobytes()
    files = [("files", (f"{prefix}_{i + 1}.jpg", jpeg, "image/jpeg")) for i in range(n)]
    return client.post("/api/enrollments", data={"name": "Carla"}, files=files, headers=ORIGIN)


def test_enrolement_camera_sans_relief_refuse(client, engine, base_vectors):
    # Une photo tenue devant la caméra : le nez ne bouge jamais dans le repère du visage.
    import numpy as np

    login(client)
    engine.app = _TurningFaceApp(np.random.default_rng(9).normal(size=512), [0] * 8)
    r = _enroll(client, "camera")
    assert r.status_code == 400 and "relief" in r.json()["detail"]["message"]


def test_enrolement_camera_avec_tete_qui_tourne(client, engine, base_vectors):
    import numpy as np

    login(client)
    # Visage inconnu de la base (pas un doublon d'alice ou bob), qui tourne la tête.
    rng = np.random.default_rng(7)
    engine.app = _TurningFaceApp(rng.normal(size=512), [0, -16, 16, 0, 2, -2, 4, 0])
    r = _enroll(client, "camera")
    assert r.status_code == 200, r.json()
    assert r.json()["added"] == 8


def test_enrolement_par_import_sans_epreuve(client, engine, base_vectors):
    import numpy as np

    login(client)
    engine.app = _TurningFaceApp(np.random.default_rng(8).normal(size=512), [0] * 8)
    assert _enroll(client, "import").status_code == 200


def test_check_face_renvoie_la_position_du_nez(client, engine, base_vectors):
    import cv2
    import numpy as np

    login(client)
    engine.app = _TurningFaceApp(base_vectors["alice"], [0])
    img = np.full((480, 640, 3), 128, np.uint8)
    cv2.putText(img, "x" * 30, (20, 240), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    r = client.post("/api/check-face", files={"file": ("c.jpg", cv2.imencode(".jpg", img)[1].tobytes(), "image/jpeg")},
                    data={"mode": "camera"}, headers=ORIGIN)
    assert r.json()["status"] == "ok" and r.json()["parallax"] is not None
    assert client.get("/api/config").json()["enroll_turn"] == 0.30


# --------------------------------------------------------------------- rôles
VIEWER = "lecteur-de-test"


def test_session_indique_le_role(client):
    assert client.get("/api/session").json() == {"authenticated": False, "role": None}
    login(client)
    assert client.get("/api/session").json() == {"authenticated": True, "role": "admin"}
    client.delete("/api/session", headers=ORIGIN)
    login(client, VIEWER)
    assert client.get("/api/session").json() == {"authenticated": True, "role": "viewer"}


def test_lecteur_consulte_sans_modifier(client, store):
    login(client, VIEWER)
    alice = store.find_by_name("alice").id
    # Consultation : tableau de bord, personnes, miniatures, état, scanner.
    assert client.get("/api/logs").status_code == 200
    assert len(client.get("/api/people").json()) == 2
    assert client.get("/health").json()["people"] == 2
    with client.websocket_connect("/ws/detect", headers=ORIGIN) as ws:
        ws.send_text("pas une image")
        assert ws.receive_json()["error"] == "image invalide"
    # Modification : refusée (403), et la base n'a pas changé.
    assert client.delete(f"/api/people/{alice}", headers=ORIGIN).status_code == 403
    assert client.post(f"/api/people/{alice}/rename", json={"name": "X"}, headers=ORIGIN).status_code == 403
    assert client.post("/api/check-face", files={"file": ("c.jpg", b"x", "image/jpeg")},
                       headers=ORIGIN).status_code == 403
    assert client.post("/api/enrollments", data={"name": "Y"}, files=[("files", ("a.jpg", b"x", "image/jpeg"))],
                       headers=ORIGIN).status_code == 403
    assert store.get_person(alice).display_name == "alice"


def test_ancienne_session_sans_role_reste_admin():
    # Sessions ouvertes avant l'arrivée des rôles : la valeur stockée était True.
    import auth

    class Conn:
        session = {auth.SESSION_KEY: True}

    assert auth.session_role(Conn()) is auth.Role.ADMIN
    Conn.session = {auth.SESSION_KEY: "inconnu"}
    assert auth.session_role(Conn()) is None

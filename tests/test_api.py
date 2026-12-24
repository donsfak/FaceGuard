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
    auth.throttle._blocked_reported.clear()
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


def test_trop_d_essais_bloque(client, store):
    for _ in range(5):
        login(client, "faux")
    assert login(client).status_code == 429
    assert login(client, "faux").status_code == 429
    # Les tentatives refusées pendant le blocage sont journalisées, une fois par minute.
    actions = [e["action"] for e in store.recent_audit()]
    assert actions.count("login_blocked") == 1 and actions.count("login_failed") == 5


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
VIEWER = "lecteur-de-test-assez-long"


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


def test_cookie_sans_session_serveur_refuse():
    # Cookie signé mais sans identifiant de session connu du serveur (ancien format,
    # session révoquée...) : aucun rôle.
    import auth

    class Conn:
        session = {auth.SESSION_KEY: "admin"}

    assert auth.session_role(Conn()) is None
    Conn.session = {auth.SESSION_KEY: "inconnu", auth.SESSION_ID_KEY: auth.sessions.open()}
    assert auth.session_role(Conn()) is None
    Conn.session = {auth.SESSION_KEY: True, auth.SESSION_ID_KEY: auth.sessions.open()}
    assert auth.session_role(Conn()) is None


def test_deconnexion_revoque_un_cookie_copie(client):
    from fastapi.testclient import TestClient

    import app as web_app

    login(client)
    stolen = client.cookies.get("faceguard_session")
    assert client.delete("/api/session", headers=ORIGIN).status_code == 204
    other = TestClient(web_app.app, cookies={"faceguard_session": stolen})
    assert other.get("/api/logs").status_code == 401
    assert other.get("/api/session").json() == {"authenticated": False, "role": None}


def test_redemarrage_revoque_les_sessions(client):
    import auth

    login(client)
    assert client.get("/api/logs").status_code == 200
    auth.sessions.clear()            # ce que fait un redémarrage du serveur
    assert client.get("/api/logs").status_code == 401


def test_session_expiree():
    import auth

    registry = auth.SessionRegistry(max_age_s=-1)
    assert not registry.active(registry.open())
    assert not registry.active(None) and not registry.active(123)


def test_reconnexion_change_l_identifiant_de_session(client):
    login(client)
    first = client.cookies.get("faceguard_session")
    login(client)
    assert client.cookies.get("faceguard_session") != first
    # L'ancien cookie ne vaut plus rien.
    from fastapi.testclient import TestClient

    import app as web_app

    assert TestClient(web_app.app, cookies={"faceguard_session": first}).get("/api/logs").status_code == 401


def test_websocket_coupe_apres_deconnexion(client):
    login(client)
    with client.websocket_connect("/ws/detect", headers=ORIGIN) as ws:
        ws.send_text("pas une image")
        assert ws.receive_json()["error"] == "image invalide"
        client.delete("/api/session", headers=ORIGIN)
        ws.send_text("pas une image")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1008


def test_nombre_de_scanners_limite(client, monkeypatch):
    from engine import stream

    monkeypatch.setattr(stream, "MAX_SCANNERS", 1)
    login(client)
    with client.websocket_connect("/ws/detect", headers=ORIGIN) as first:
        with client.websocket_connect("/ws/detect", headers=ORIGIN) as second, \
                pytest.raises(WebSocketDisconnect) as exc:
            second.receive_text()
        assert exc.value.code == 1013
        first.send_text("pas une image")
        assert first.receive_json()["error"] == "image invalide"
    # Le premier scanner fermé, la place est libre.
    with client.websocket_connect("/ws/detect", headers=ORIGIN) as again:
        again.send_text("pas une image")
        assert again.receive_json()["error"] == "image invalide"


def test_entetes_de_securite(client, store):
    page = client.get("/")
    csp = page.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp
    assert page.headers["x-frame-options"] == "DENY"
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "same-origin"
    assert "camera=(self)" in page.headers["permissions-policy"]
    assert "strict-transport-security" not in page.headers          # pas de HTTPS en test
    assert page.headers["cache-control"] == "no-cache"              # index.html garde son propre réglage
    # Aussi sur les refus, et l'API n'est jamais gardée en cache.
    refused = client.get("/api/logs")
    assert refused.status_code == 401 and refused.headers["cache-control"] == "no-store"
    assert "content-security-policy" in refused.headers
    login(client)
    assert client.get("/api/logs").headers["cache-control"] == "no-store"


def test_documentation_api_masquee(client):
    # Sans FACEGUARD_API_DOCS=1, ces adresses tombent sur l'interface React (sans donnée).
    for path in ("/docs", "/openapi.json", "/redoc"):
        r = client.get(path)
        assert r.status_code == 200 and "root" in r.text and "openapi" not in r.text.lower()


def test_mots_de_passe_trop_courts(monkeypatch, capsys):
    import auth

    monkeypatch.setenv("FACEGUARD_ADMIN_PASSWORD", "court")
    temporary = auth._load_password()
    assert temporary != "court" and len(temporary) >= auth.MIN_PASSWORD_LENGTH
    assert "trop court" in capsys.readouterr().out
    monkeypatch.setenv("FACEGUARD_ADMIN_PASSWORD", "un-mot-de-passe-assez-long")
    assert auth._load_password() == "un-mot-de-passe-assez-long"

    monkeypatch.setenv("FACEGUARD_VIEWER_PASSWORD", "lect")
    assert auth._load_viewer_password("un-mot-de-passe-assez-long") == ""
    monkeypatch.setenv("FACEGUARD_VIEWER_PASSWORD", "un-mot-de-passe-assez-long")
    assert auth._load_viewer_password("un-mot-de-passe-assez-long") == ""      # identique à l'admin
    monkeypatch.setenv("FACEGUARD_VIEWER_PASSWORD", "lecteur-poste-accueil")
    assert auth._load_viewer_password("un-mot-de-passe-assez-long") == "lecteur-poste-accueil"
    monkeypatch.delenv("FACEGUARD_VIEWER_PASSWORD")
    assert auth._load_viewer_password("un-mot-de-passe-assez-long") == ""


def test_limitation_des_essais_garde_une_memoire_bornee(monkeypatch):
    import auth

    throttle = auth.LoginThrottle(max_failures=2, window_s=0.0)
    throttle._failures = {f"10.0.{i // 256}.{i % 256}": [0.0] for i in range(10_001)}
    throttle.record_failure("192.168.1.1")
    assert len(throttle._failures) == 1
    throttle._blocked_reported = {f"10.0.{i // 256}.{i % 256}": 0.0 for i in range(10_001)}
    assert throttle.should_report_blocked("192.168.1.1", interval_s=60)
    assert len(throttle._blocked_reported) == 1
    assert not throttle.should_report_blocked("192.168.1.1", interval_s=60)   # une fois par minute


def test_journal_d_audit_des_actions_admin(client, store):
    login(client, "faux")
    login(client)
    alice = store.find_by_name("alice").id
    bob = store.find_by_name("bob").id
    client.post(f"/api/people/{alice}/rename", json={"name": "Alice K"}, headers=ORIGIN)
    client.delete(f"/api/people/{bob}", headers=ORIGIN)
    entries = client.get("/api/audit").json()
    assert [e["action"] for e in entries] == ["delete", "rename", "login", "login_failed"]
    assert entries[0]["target_id"] == bob and entries[0]["detail"] == "bob" and entries[0]["actor"] == "admin"
    assert entries[1]["detail"] == "alice -> Alice K"
    assert entries[3]["actor"] == "?" and entries[3]["ip"]
    client.delete("/api/session", headers=ORIGIN)
    assert store.recent_audit(1)[0]["action"] == "logout"


def test_journal_d_audit_reserve_a_l_admin(client):
    assert client.get("/api/audit").status_code == 401
    login(client, VIEWER)
    assert client.get("/api/audit").status_code == 403


def test_avertissement_fichiers_lisibles_par_tous(tmp_path, capsys):
    import app as web_app

    secret = tmp_path / "secret.env"
    secret.write_text("x")
    secret.chmod(0o600)
    web_app._warn_exposed_files([secret, tmp_path / "absent"])
    assert capsys.readouterr().out == ""
    secret.chmod(0o644)
    web_app._warn_exposed_files([secret])
    assert "Lisible(s) par tous" in capsys.readouterr().out

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ORIGIN = {"origin": "http://testserver"}
PASSWORD = "mot-de-passe-de-test"


@pytest.fixture
def client(engine):
    import app as web_app

    import auth

    auth.throttle._failures.clear()
    web_app.app.state.engine = engine        # TestClient sans « with » : le vrai modèle n'est pas chargé
    return TestClient(web_app.app)


def login(client, password=PASSWORD, next_="/"):
    return client.post("/login", data={"password": password, "next": next_}, headers=ORIGIN,
                       follow_redirects=False)


def test_pages_et_api_exigent_une_connexion(client):
    r = client.get("/people", headers={"accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/people"
    assert client.get("/api/logs").status_code == 401
    assert client.post("/people/alice/delete", headers=ORIGIN).status_code == 401
    assert client.get("/login").status_code == 200


def test_health_public_sans_details(client):
    assert client.get("/health").json() == {"status": "ok"}
    login(client)
    assert client.get("/health").json()["people"] == 2


def test_connexion(client):
    assert login(client, "faux").status_code == 401
    r = login(client)
    assert r.status_code == 303 and r.headers["location"] == "/"
    data = client.get("/api/logs").json()
    assert data["stats"]["registered"] == 2


def test_redirection_externe_refusee(client):
    assert login(client, next_="//site-pirate.com").headers["location"] == "/"
    client.cookies.clear()
    assert login(client, next_="/\\site-pirate.com").headers["location"] == "/"


def test_trop_d_essais_bloque(client):
    for _ in range(5):
        login(client, "faux")
    assert login(client).status_code == 429


def test_csrf_requete_d_un_autre_site_refusee(client):
    login(client)
    assert client.post("/people/alice/delete").status_code == 403                       # sans Origin
    assert client.post("/people/alice/delete", headers={"origin": "http://pirate.example"}).status_code == 403
    r = client.post("/people/alice/delete", headers={**ORIGIN, "accept": "application/json"})
    assert r.status_code == 200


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
    client.post("/logout", headers=ORIGIN)
    assert client.get("/api/logs").status_code == 401

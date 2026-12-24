"""
Plateforme web FaceGuard (FastAPI) — point d'assemblage.

Lancement (depuis le dossier web/) :
    uvicorn app:app --host 127.0.0.1 --port 8001 --ws-max-size 3000000

Organisation :
    app.py        démarrage (moteur, base locale, Supabase), middlewares, routeurs
    auth.py       session, rôles (admin / lecteur), CSRF, limitation des essais
    headers.py    en-têtes de sécurité HTTP (CSP, anti-clickjacking...)
    deps.py       accès au moteur, à la base et aux services (dépendances FastAPI)
    routers/      routes HTTP par domaine : session, people, enrollment, attendance, system
    services/     règles métier, indépendantes de FastAPI (testables seules)
    engine/       flux WebSocket du scanner
    database/     synchronisation Supabase

L'interface est une application React (dossier frontend/), compilée dans
web/spa/ par `npm run build` et servie ici : même origine, donc le cookie de
session, la protection CSRF et le WebSocket fonctionnent sans configuration.

API (JSON ; tout /api/* exige une session, sauf /api/session ; « admin » = rôle requis) :
    GET    /api/session              session ouverte ? rôle ?
    POST   /api/session              connexion {password}
    DELETE /api/session              déconnexion
    GET    /api/config               paramètres de l'enrôlement
    GET    /api/people               personnes connues (+ dernier passage)
    GET    /api/people/{id}/photo    miniature du visage
    POST   /api/people/{id}/rename   admin — renomme {name} (embeddings et pointages suivent)
    DELETE /api/people/{id}          admin — retire une personne (photos et embeddings effacés)
    POST   /api/check-face           admin — contrôle qualité d'une image
    POST   /api/enrollments          admin — enrôlement : 8 à 10 photos
    GET    /api/logs                 pointages + statistiques du jour
    GET    /api/audit                admin — journal des actions (connexions, enrôlements...)
    GET    /health                   état du moteur (public : statut seul)
    WS     /ws/detect                flux de reconnaissance (scanner)
    GET    /*                        application React (index.html)

La documentation interactive de l'API (/docs, /openapi.json) n'est servie que si
FACEGUARD_API_DOCS=1 : publique, elle donnerait le plan de l'API à n'importe qui.
"""

import os
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent
ROOT_DIR = WEB_DIR.parent
sys.path.insert(0, str(ROOT_DIR))  # accès au module partagé core/

from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402

import auth  # noqa: E402
import headers  # noqa: E402
from core import config  # noqa: E402
from core.engine import FaceEngine  # noqa: E402
from core.migration import migrate_if_needed  # noqa: E402
from core.store import LocalStore  # noqa: E402
from database import client as db_client  # noqa: E402
from database.crud import Repository  # noqa: E402
from engine.stream import gate as stream_gate  # noqa: E402
from routers import attendance, enrollment, people, session, system  # noqa: E402
from services.errors import ServiceError  # noqa: E402
from services.retention import RetentionService  # noqa: E402


def _startup_sync(repo: Repository, store: LocalStore):
    """Au démarrage, en arrière-plan : copie les personnes dans Supabase et envoie
    les pointages restés en attente (coupure réseau, script webcam hors ligne)."""
    for person in store.list_persons(active_only=False):
        repo.sync_person(person)
    sent = repo.sync()
    if sent:
        print(f"[DB] {sent} pointage(s) en attente envoyé(s) à Supabase.")


def _warn_exposed_files(paths: list[Path]):
    """Embeddings, photos et secrets ne doivent être lisibles que par le compte qui
    fait tourner le serveur. Un disque NTFS/FAT monté pour tous (droits 777) ne le
    permet pas : voir « Protéger les données » dans le README."""
    exposed = [p for p in paths if p.exists() and p.stat().st_mode & 0o004]
    if exposed:
        print("[SÉCURITÉ] Lisible(s) par tous les comptes de la machine : "
              + ", ".join(str(p) for p in exposed)
              + " -> voir « Protéger les données » dans le README.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = LocalStore(config.LOCAL_DB_PATH)
    _warn_exposed_files([config.LOCAL_DB_PATH, config.DATASET_DIR, auth.ENV_FILE])
    migrate_if_needed(store, config.ENCODINGS_PATH, config.RECOGNITION_LOG)
    # Le moteur (≈ 300 Mo de modèles) est chargé une seule fois au démarrage.
    app.state.engine = FaceEngine(store)
    app.state.repo = Repository(store, db_client.supabase)
    restored = stream_gate.restore(store)
    if restored:
        print(f"[POINTAGE] {restored} personne(s) déjà pointée(s) dans les "
              f"{config.ATTENDANCE_WINDOW_MINUTES:g} dernières minutes : pas de nouveau pointage avant la fin de la fenêtre.")
    threading.Thread(target=_startup_sync, args=(app.state.repo, store), daemon=True).start()
    stop_sync = app.state.repo.start_background_sync()
    stop_retention = RetentionService(store, app.state.repo).start()
    yield
    stop_sync.set()
    stop_retention.set()
    store.close()


API_DOCS = os.getenv("FACEGUARD_API_DOCS", "0") == "1"
app = FastAPI(title="FaceGuard — Contrôle d'accès IA", lifespan=lifespan,
              docs_url="/docs" if API_DOCS else None, redoc_url=None,
              openapi_url="/openapi.json" if API_DOCS else None)
# Ordre important : le dernier middleware ajouté s'exécute en premier. La session
# doit donc être ajoutée APRÈS AuthMiddleware pour être lue par lui ; les en-têtes
# de sécurité en dernier, pour couvrir aussi les refus (401, 403).
app.add_middleware(auth.AuthMiddleware)
app.add_middleware(SessionMiddleware, secret_key=auth.SECRET_KEY, session_cookie="faceguard_session",
                   max_age=auth.SESSION_MAX_AGE_S, same_site="strict", https_only=auth.SECURE_COOKIES)
app.add_middleware(headers.SecurityHeadersMiddleware, hsts=auth.SECURE_COOKIES)


@app.exception_handler(ServiceError)
async def service_error(_: Request, exc: ServiceError):
    """Un refus métier (nom pris, photos sans relief...) devient une réponse HTTP."""
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


for module in (session, people, enrollment, attendance, system):
    app.include_router(module.router)


# --------------------------------------------------------- application React
# Compilée par `npm run build` (frontend/ -> web/spa/).
SPA_DIR = Path(os.getenv("FACE_SPA_DIR", WEB_DIR / "spa"))
if (SPA_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=SPA_DIR / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    """Toutes les autres adresses (/, /scanner, /people...) renvoient l'application
    React, qui gère la navigation. Elle ne contient aucune donnée : publique."""
    if path.startswith(("api/", "ws/")):
        raise HTTPException(status_code=404)
    index = SPA_DIR / "index.html"
    if not index.is_file():
        return PlainTextResponse("Interface non compilée : cd frontend && npm ci && npm run build", status_code=503)
    # Jamais en cache : index.html référence les fichiers compilés du moment.
    return FileResponse(index, headers={"Cache-Control": "no-cache"})

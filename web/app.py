"""
Plateforme web FaceGuard (FastAPI).

Lancement (depuis le dossier web/) :
    uvicorn app:app --host 127.0.0.1 --port 8001

L'interface est une application React (dossier frontend/), compilée dans
web/spa/ par `npm run build` et servie ici : même origine, donc le cookie de
session, la protection CSRF et le WebSocket fonctionnent sans configuration.

API (JSON ; tout /api/* exige une session, sauf /api/session) :
    GET    /api/session              session ouverte ?
    POST   /api/session              connexion {password}
    DELETE /api/session              déconnexion
    GET    /api/config               paramètres de l'enrôlement
    GET    /api/people               personnes connues (+ dernier passage)
    POST   /api/people/{id}/rename   renomme {name} (embeddings et pointages suivent)
    DELETE /api/people/{id}          retire une personne (photos archivées)
    GET    /api/people/{id}/photo    miniature du visage
    POST   /api/enrollments          enrôlement : 8 à 10 photos (caméra et/ou import)
    POST   /api/check-face           contrôle qualité d'une image
    GET    /api/logs                 pointages + statistiques du jour
    GET    /health                   état du moteur (public : statut seul)
    WS     /ws/detect                flux de reconnaissance
    GET    /*                        application React (index.html)
"""

import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent
ROOT_DIR = WEB_DIR.parent
sys.path.insert(0, str(ROOT_DIR))  # accès au module partagé core/

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket  # noqa: E402
from fastapi.responses import FileResponse, PlainTextResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from starlette.middleware.sessions import SessionMiddleware  # noqa: E402

import auth  # noqa: E402
from core import config  # noqa: E402
from core.attendance import compute_stats, day_start_utc, is_suspicious, local_tz  # noqa: E402
from core.engine import FaceEngine, choose_consistent_faces, largest_face, normalize_name  # noqa: E402
from core.migration import migrate_if_needed  # noqa: E402
from core.store import LocalStore, NameTaken, Person  # noqa: E402
from core.tracking import parallax_coords  # noqa: E402
from database import client as db_client  # noqa: E402
from database.crud import Repository, supabase_status  # noqa: E402
from engine.stream import gate as stream_gate  # noqa: E402
from engine.stream import websocket_endpoint  # noqa: E402

# Quota d'un enrôlement : 8 à 10 photos, prises avec la caméra (poses guidées)
# et/ou importées. Quelques photos peuvent être écartées à l'analyse (visage
# absent, autre personne...) : il en faut au moins MIN_VALID_PHOTOS exploitables.
MIN_PHOTOS = 8
MAX_PHOTOS = 10
MIN_VALID_PHOTOS = 6
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
# Photo importée : largeur minimale du visage en pixels (la règle « 16 % de
# l'image » de la caméra n'a pas de sens pour une photo de 4000 px de large).
MIN_IMPORT_FACE_PX = 80
# Photo importée avec d'autres visages : acceptée si le visage principal a une
# surface au moins 2,5 fois plus grande que le suivant.
DOMINANT_FACE_RATIO = 2.5
# Similarité minimale d'une capture au profil moyen des autres captures.
SAME_PERSON_MIN_SIM = 0.35
# Au-dessus, le nouveau visage est déjà connu sous un autre nom.
DUPLICATE_SIM = 0.55
# En dessous de 3 photos caméra, pas de vérification du relief (enrôlement par import).
MIN_CAMERA_PHOTOS_FOR_RELIEF = 3


def _startup_sync(repo: Repository, store: LocalStore):
    """Au démarrage, en arrière-plan : copie les personnes dans Supabase et envoie
    les pointages restés en attente (coupure réseau, script webcam hors ligne)."""
    for person in store.list_persons(active_only=False):
        repo.sync_person(person)
    sent = repo.sync()
    if sent:
        print(f"[DB] {sent} pointage(s) en attente envoyé(s) à Supabase.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = LocalStore(config.LOCAL_DB_PATH)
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
    yield
    stop_sync.set()
    store.close()


app = FastAPI(title="FaceGuard — Contrôle d'accès IA", lifespan=lifespan)
# Ordre important : le dernier middleware ajouté s'exécute en premier. La session
# doit donc être ajoutée APRÈS AuthMiddleware pour être lue par lui.
app.add_middleware(auth.AuthMiddleware)
app.add_middleware(SessionMiddleware, secret_key=auth.SECRET_KEY, session_cookie="faceguard_session",
                   max_age=12 * 3600, same_site="strict", https_only=auth.SECURE_COOKIES)
# Application React compilée (frontend/ -> npm run build -> web/spa/).
SPA_DIR = Path(os.getenv("FACE_SPA_DIR", WEB_DIR / "spa"))
if (SPA_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=SPA_DIR / "assets"), name="assets")


TZ = local_tz(config.TIMEZONE)


def _store() -> LocalStore:
    return app.state.engine.store


def _repo() -> Repository:
    return app.state.repo


def _person_or_404(person_id: str) -> Person:
    person = _store().get_person(person_id)
    if person is None:
        raise HTTPException(status_code=404, detail="Personne inconnue.")
    return person


def _with_current_names(logs: list[dict]) -> list[dict]:
    """Affiche le nom ACTUEL de chaque personne : un pointage fait avant un
    renommage suit la personne grâce à son identifiant."""
    names = {p.id: p.display_name for p in _store().list_persons(active_only=False)}
    return [{**l, "user_name": names.get(l.get("person_id"), l.get("user_name"))} for l in logs]


def _dashboard_payload(limit: int = 100):
    # Le journal affiche les `limit` derniers pointages, mais les statistiques
    # portent sur TOUTE la journée (avant : sur ces `limit` lignes seulement).
    logs, source = _repo().recent(limit)
    today = _with_current_names(_repo().since(day_start_utc(TZ)))
    persons = _store().list_persons()
    stats = compute_stats(today, [p.display_name for p in persons])
    return {"source": source, "supabase_status": supabase_status(), "logs": _with_current_names(logs), "stats": stats,
            # nom -> identifiant : le tableau de bord affiche la miniature des présents et absents
            "person_ids": {p.display_name: p.id for p in persons}}


# --------------------------------------------------------------- session
class LoginBody(BaseModel):
    password: str = ""


class RenameBody(BaseModel):
    name: str


@app.get("/api/session")
def session_state(request: Request):
    return {"authenticated": auth.is_authenticated(request)}


@app.post("/api/session", status_code=204)
def login(body: LoginBody, request: Request):
    ip = request.client.host if request.client else "?"
    if auth.throttle.blocked(ip):
        raise HTTPException(status_code=429, detail="Trop de tentatives. Réessayez dans quelques minutes.")
    if not auth.check_password(body.password):
        auth.throttle.record_failure(ip)
        raise HTTPException(status_code=401, detail="Mot de passe incorrect.")
    auth.throttle.reset(ip)
    request.session.clear()
    request.session[auth.SESSION_KEY] = True
    return Response(status_code=204)


@app.delete("/api/session", status_code=204)
def logout(request: Request):
    request.session.clear()
    return Response(status_code=204)


# -------------------------------------------------------------- personnes
@app.get("/api/config")
def api_config():
    return {"min_photos": MIN_PHOTOS, "max_photos": MAX_PHOTOS, "enroll_turn": config.ENROLL_TURN}


@app.get("/api/people")
def list_people():
    logs, _ = _repo().recent(300)
    last_seen = {}
    for l in _with_current_names(logs):  # logs triés du plus récent au plus ancien
        n = l.get("user_name")
        if n and n not in last_seen and not is_suspicious(l.get("liveness_status")):
            last_seen[n] = l.get("timestamp")
    return [{"id": p.id, "name": p.display_name, "count": p.embeddings, "last_seen": last_seen.get(p.display_name),
             "has_photo": p.has_thumbnail or (config.DATASET_DIR / p.display_name).is_dir()}
            for p in _store().list_persons()]


# --------------------------------------------------------------------- API
@app.post("/api/enrollments")
def register_user(name: str = Form(...), files: list[UploadFile] = File(...),
                  source: str = Form("camera")):
    """Enrôlement à partir de 8 à 10 photos : captures guidées (caméra) et/ou
    photos importées (galerie, appareil photo, dossier). Les fichiers envoyés
    par l'interface sont nommés camera_<n>.jpg ou import_<n>.jpg.

    Si le nom existe déjà, les nouvelles photos complètent son profil, après
    vérification qu'elles montrent bien la même personne.

    `def` (et non `async def`) : FastAPI exécute la fonction dans un thread,
    l'extraction des embeddings ne bloque donc pas le serveur.
    """
    engine: FaceEngine = app.state.engine
    try:
        clean_name = engine.canonical_name(normalize_name(name))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not MIN_PHOTOS <= len(files) <= MAX_PHOTOS:
        raise HTTPException(status_code=400,
                            detail=f"Envoyez entre {MIN_PHOTOS} et {MAX_PHOTOS} photos ({len(files)} reçue(s)).")

    rejected = []                        # [{file, reason}] : renvoyé à l'interface
    faces_per_image, images, filenames, sources = [], [], [], []
    for upload in files:
        fname = upload.filename or "photo"
        content = upload.file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            rejected.append({"file": fname, "reason": "fichier de plus de 5 Mo"})
            continue
        frame = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            rejected.append({"file": fname, "reason": "image illisible"})
            continue
        faces = [f for f in engine.detect(frame) if f.det_score >= 0.5]
        if not faces:
            rejected.append({"file": fname, "reason": "aucun visage détecté"})
            continue
        faces_per_image.append(faces)
        images.append(frame)
        filenames.append(fname)
        sources.append("import" if fname.startswith("import") or source == "import" else "web")

    # Dans chaque photo on garde le visage cohérent avec les autres photos
    # (une personne en arrière-plan n'est pas enrôlée par erreur).
    chosen, _ = choose_consistent_faces(faces_per_image, min_sim=SAME_PERSON_MIN_SIM)
    embeddings, kept, camera_parallax = [], [], []
    for emb, faces, img, src, fname in zip(chosen, faces_per_image, images, sources, filenames):
        if emb is None:
            rejected.append({"file": fname, "reason": "ne ressemble pas aux autres photos"})
            continue
        embeddings.append(emb)
        kept.append((img, src))
        if src == "web":
            face = max(faces, key=lambda f: float(f.normed_embedding @ emb))   # le visage retenu
            coords = parallax_coords(face.kps)
            if coords is not None:
                camera_parallax.append(coords[0])

    # Épreuve de relief : des photos prises à la caméra d'une photo (ou d'un écran)
    # montrent toujours le nez au même endroit du visage ; une vraie tête qui suit les
    # poses « Gauche » / « Droite » non (voir core/tracking.py et config.ENROLL_PARALLAX).
    if len(camera_parallax) >= MIN_CAMERA_PHOTOS_FOR_RELIEF:
        relief = float(np.ptp(camera_parallax))
        if relief < config.ENROLL_PARALLAX:
            raise HTTPException(
                status_code=400,
                detail={"message": "Les photos prises à la caméra ne montrent pas de relief (étendue "
                                   f"{relief:.2f}, minimum {config.ENROLL_PARALLAX:.2f}) : la personne doit "
                                   "vraiment tourner la tête pour les poses « Gauche » et « Droite ». "
                                   "Une photo ou un écran présenté à la caméra ne peut pas être enrôlé.",
                        "rejected": rejected},
            )

    existing = _store().find_by_name(clean_name)
    existing_count = existing.embeddings if existing else 0
    minimum = MIN_VALID_PHOTOS
    if len(embeddings) < minimum:
        raise HTTPException(
            status_code=400,
            detail={"message": f"Visage exploitable sur {len(embeddings)} photo(s) seulement (minimum {minimum}). "
                               "Utilisez des photos où la personne est nette, de face et bien éclairée.",
                    "rejected": rejected},
        )
    mean = np.mean(embeddings, axis=0)
    mean /= np.linalg.norm(mean)

    if existing_count:
        # Ajout à une personne existante : les photos doivent lui ressembler.
        sim_to_profile = engine.similarity_to_person(mean, existing.id)
        if sim_to_profile < SAME_PERSON_MIN_SIM:
            raise HTTPException(
                status_code=409,
                detail=f"Ces photos ne semblent pas montrer « {clean_name} » (similarité {sim_to_profile:.2f}). "
                       "Vérifiez le nom ou les photos.",
            )
    else:
        # Nouvelle personne : ce visage n'est pas déjà enregistré sous un autre nom.
        match = engine.match(mean)
        if match.person_id is not None and match.similarity >= DUPLICATE_SIM:
            raise HTTPException(status_code=409, detail=f"Ce visage est déjà enregistré sous le nom « {match.name} » "
                                                        f"(similarité {match.similarity:.2f}).")

    # Les photos sont aussi rangées dans dataset/<nom>/ : un ré-encodage complet
    # (src/02_encode_faces.py) conservera donc les personnes enrôlées via le web.
    person_dir = config.DATASET_DIR / clean_name
    person_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    for i, (img, src) in enumerate(kept):
        cv2.imwrite(str(person_dir / f"{clean_name}_{src}_{stamp}_{i}.jpg"), img)

    # Une seule transaction en base locale, puis mise à jour de l'index FAISS à chaud.
    person = engine.add_person(clean_name, embeddings, source="web")
    _repo().sync_person(person)
    total = existing_count + len(embeddings)
    if existing_count:
        message = f"{len(embeddings)} photo(s) ajoutée(s) au profil de {clean_name} ({total} au total)."
    else:
        message = f"{clean_name} enrôlé(e) avec succès ({len(embeddings)}/{len(files)} photos validées)."
    return {
        "status": "success",
        "person_id": person.id,
        "name": clean_name,
        "added": len(embeddings),
        "total": total,
        "updated": bool(existing_count),
        "rejected": rejected,
        "message": message,
    }


def _person_dir(name: str):
    """dataset/<nom>/, ou None si le nom sortirait du dossier dataset."""
    folder = config.DATASET_DIR / name
    return folder if folder.resolve().parent == config.DATASET_DIR.resolve() else None


@app.delete("/api/people/{person_id}")
def delete_person(person_id: str):
    person = _person_or_404(person_id)
    name = person.display_name
    app.state.engine.remove_person(person_id)
    _repo().delete_person(person_id)
    # On archive le dossier photo plutôt que de le supprimer.
    src = _person_dir(name)
    if src is not None and src.is_dir():
        archive = config.ROOT_DIR / "dataset_archive"
        archive.mkdir(exist_ok=True)
        src.rename(archive / f"{name}_{time.strftime('%Y%m%d_%H%M%S')}")
    return {"status": "success", "message": f"{name} a été retiré(e) de la base."}


@app.post("/api/people/{person_id}/rename")
def rename_person(person_id: str, body: RenameBody):
    """Renomme une personne. Son identifiant ne change pas : ses embeddings, sa
    miniature et ses pointages passés la suivent."""
    person = _person_or_404(person_id)
    try:
        new_name = normalize_name(body.name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    old_dir, new_dir = _person_dir(person.display_name), _person_dir(new_name)
    # Vérifié AVANT de toucher à la base : un dossier dataset/<nouveau nom>/ qui
    # appartient à autre chose (photos laissées par le script d'encodage...) ferait
    # échouer le renommage du dossier après coup et laisserait base et disque incohérents.
    if (new_dir is not None and new_dir.exists() and old_dir is not None
            and not (old_dir.exists() and os.path.samefile(old_dir, new_dir))):
        raise HTTPException(status_code=409, detail=f"Le dossier dataset/{new_name}/ existe déjà : "
                                                    "renommez-le ou archivez-le d'abord.")
    try:
        renamed = app.state.engine.rename_person(person_id, new_name)
    except NameTaken as exc:
        raise HTTPException(status_code=409, detail=f"« {exc} » est déjà le nom d'une autre personne.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if old_dir is not None and new_dir is not None and old_dir.is_dir() and old_dir != new_dir:
        if new_dir.exists():
            # Seule la casse change sur un disque insensible à la casse (NTFS) : passage par un nom temporaire.
            tmp = old_dir.with_name(f"{old_dir.name}.renommage")
            old_dir.rename(tmp)
            old_dir = tmp
        old_dir.rename(new_dir)
    _repo().sync_person(renamed)
    return {"status": "success", "person_id": renamed.id, "name": renamed.display_name,
            "message": f"{person.display_name} s'appelle maintenant {renamed.display_name}."}


@app.get("/api/logs")
def api_logs(limit: int = 100):
    return _dashboard_payload(max(1, min(limit, 500)))


@app.post("/api/check-face")
def check_face(file: UploadFile = File(...), mode: str = Form("camera")):
    """Contrôle qualité d'une image : image de la caméra avant capture (mode
    "camera") ou photo importée par l'utilisateur (mode "import").

    Retourne un statut simple + un message à afficher à l'utilisateur :
    none | multiple | too_small | too_dark | blurry | ok
    """
    engine: FaceEngine = app.state.engine
    frame = cv2.imdecode(np.frombuffer(file.file.read(MAX_UPLOAD_BYTES), np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise HTTPException(status_code=400, detail="Image illisible.")
    h, w = frame.shape[:2]
    faces = [f for f in engine.detect(frame) if f.det_score >= 0.5]
    imported = mode == "import"

    def reply(status, message, face=None, **extra):
        box = [int(v) for v in face.bbox] if face is not None else None
        return {"status": status, "message": message, "faces": len(faces), "box": box,
                "frame_size": [w, h], **extra}

    if not faces:
        return reply("none", "Aucun visage détecté." if imported
                     else "Aucun visage détecté : placez votre visage dans le cadre.")
    background = 0
    if len(faces) > 1:
        # Photo importée : une personne en arrière-plan est tolérée si le visage
        # principal est nettement plus grand (l'enrôlement retient ensuite, photo
        # par photo, le visage cohérent avec les autres photos).
        areas = sorted(((f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]), i) for i, f in enumerate(faces))
        if not (imported and areas[-1][0] >= DOMINANT_FACE_RATIO * areas[-2][0]):
            return reply("multiple", "Plusieurs visages de taille comparable : recadrez la photo sur la personne." if imported
                         else "Plusieurs visages détectés : une seule personne devant la caméra.",
                         largest_face(faces))
        background = len(faces) - 1
        face = faces[areas[-1][1]]
    else:
        face = faces[0]
    x1, y1, x2, y2 = (int(v) for v in face.bbox)
    if imported and (x2 - x1) < MIN_IMPORT_FACE_PX:
        return reply("too_small", f"Visage trop petit (moins de {MIN_IMPORT_FACE_PX} pixels) : utilisez une photo plus rapprochée.", face)
    if not imported and (x2 - x1) < 0.16 * w:
        return reply("too_small", "Approchez-vous de la caméra.", face)
    crop = cv2.cvtColor(frame[max(0, y1):y2, max(0, x1):x2], cv2.COLOR_BGR2GRAY)
    if crop.size and crop.mean() < 55:
        return reply("too_dark", "Visage trop sombre." if imported
                     else "Visage trop sombre : ajoutez de la lumière face à vous.", face)
    if crop.size and cv2.Laplacian(crop, cv2.CV_64F).var() < 25:
        return reply("blurry", "Photo floue." if imported else "Image floue : restez immobile un instant.", face)
    if not imported:
        # Enrôlement par la caméra : on refuse d'enregistrer une photo ou un écran
        # présenté à la place d'un vrai visage. (Les photos importées sont des
        # photos par définition : ce contrôle ne s'y applique pas.)
        live = engine.live_score(frame, face)
        if live is not None and live < config.LIVENESS_SPOOF_THRESHOLD:
            return reply("spoof", "Photo ou écran détecté : présentez votre vrai visage à la caméra.", face,
                         live_score=round(live, 3))
    name, sim = engine.identify(face.normed_embedding)
    known = None if name == config.UNKNOWN_LABEL else name
    coords = parallax_coords(face.kps)
    return reply("ok", "Photo exploitable." if imported else "Parfait, ne bougez plus.", face,
                 known_as=known, similarity=round(sim, 3), background_faces=background,
                 # position du nez dans le repère (yeux, bouche) : l'interface vérifie que la
                 # tête a vraiment tourné pour les poses « Gauche » / « Droite »
                 parallax=None if coords is None else round(coords[0], 4))


def _make_thumbnail(person: Person) -> bytes | None:
    """Miniature 160x160 du visage, prise dans dataset/<nom>/. On choisit le visage le
    plus proche du profil moyen de la personne : « le plus grand visage » montrait
    parfois quelqu'un d'autre (personne en arrière-plan)."""
    engine: FaceEngine = app.state.engine
    folder = _person_dir(person.display_name)
    centroid = engine.person_centroid(person.id)
    if folder is None or not folder.is_dir() or centroid is None:
        return None
    photos = sorted(p for p in folder.iterdir() if p.suffix.lower() in config.IMAGE_EXTENSIONS)
    best, best_score = None, -1.0
    for path in photos[:10]:
        img = cv2.imread(str(path))
        if img is None:
            continue
        for face in engine.detect(img):
            score = float(face.normed_embedding @ centroid)
            if score > best_score:
                best, best_score = (img, face), score
        if best_score > 0.75:  # assez ressemblant : inutile de continuer
            break
    if best is None or best_score < 0.3:
        return None
    img, face = best
    x1, y1, x2, y2 = (int(v) for v in face.bbox)
    m = int(0.35 * (x2 - x1))
    crop = img[max(0, y1 - m):y2 + m, max(0, x1 - m):x2 + m]
    side = min(crop.shape[:2])
    cy, cx = crop.shape[0] // 2, crop.shape[1] // 2
    crop = cv2.resize(crop[cy - side // 2:cy + side // 2, cx - side // 2:cx + side // 2], (160, 160))
    return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()


@app.get("/api/people/{person_id}/photo")
def person_photo(person_id: str):
    """Miniature du visage. Calculée une seule fois puis gardée en base locale
    (avant : recalculée à chaque redémarrage, dans un cache mémoire sans limite)."""
    person = _person_or_404(person_id)
    jpeg = _store().get_thumbnail(person_id)
    if jpeg is None:
        # b"" mémorise « aucun visage exploitable » : sans cela, chaque affichage
        # relancerait la détection sur 10 photos.
        jpeg = _make_thumbnail(person) or b""
        _store().set_thumbnail(person_id, jpeg)
    if not jpeg:
        raise HTTPException(status_code=404)
    return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@app.get("/health")
def health(request: Request):
    # Public pour la supervision (Docker, load balancer), mais sans détail :
    # le nombre de personnes ou le seuil ne regardent que l'opérateur connecté.
    if not auth.is_authenticated(request):
        return {"status": "ok"}
    engine: FaceEngine = app.state.engine
    people = _store().list_persons()
    return {"status": "ok", "people": len(people), "embeddings": sum(p.embeddings for p in people),
            "threshold": engine.threshold, "knn_k": engine.knn_k, "supabase": supabase_status()}


@app.websocket("/ws/detect")
async def detect_faces(websocket: WebSocket):
    await websocket_endpoint(websocket, websocket.app.state.engine, websocket.app.state.repo)


# --------------------------------------------------------- application React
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

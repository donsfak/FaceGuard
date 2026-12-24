"""
WebSocket temps réel : le navigateur envoie des images JPEG (data URL base64),
le serveur répond avec la liste des visages détectés et identifiés.

Corrections par rapport à la version précédente :
  - un FaceTracker PAR connexion (avant : état partagé entre tous les clients) ;
  - l'inférence tourne dans un thread (asyncio.to_thread) : elle ne bloque plus
    la boucle asyncio, donc le dashboard et les autres clients restent réactifs ;
  - un pointage n'est enregistré que si la vivacité est validée ET l'identité
    stable (avant, les visages en "Analyse..." étaient déjà pointés) ;
  - une personne n'est pointée qu'une fois par fenêtre (30 min par défaut,
    avant : toutes les 10 s) et les tentatives de fraude sont enregistrées
    (avant : jamais, la carte « Alertes » restait à 0) ;
  - la connexion exige une session opérateur et une origine de ce site ; la
    session est revérifiée à chaque image (déconnexion = scanner coupé) ;
  - au plus FACEGUARD_MAX_SCANNERS scanners ouverts en même temps et 20 images
    par seconde par scanner : un client ne peut pas saturer le processeur.
"""

import asyncio
import base64
import binascii
import os
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from fastapi import WebSocket, WebSocketDisconnect, status

import auth
from core import config
from core.attendance import SPOOF_STATUS, AttendanceGate
from core.tracking import ChallengeGuard, FaceTracker

MAX_FRAME_BYTES = 2_000_000
MAX_SCANNERS = int(os.getenv("FACEGUARD_MAX_SCANNERS", "4"))
# L'interface envoie l'image suivante 60 ms après chaque réponse : 20 images/s
# laisse de la marge à un client normal et freine un client qui inonde le serveur.
MIN_FRAME_INTERVAL_S = 0.05
_open_scanners = 0
gate = AttendanceGate(window_seconds=config.ATTENDANCE_WINDOW_MINUTES * 60)
# Échecs du défi anti-rejeu par identité, communs à TOUS les scanners : ouvrir un
# second scanner (ou recharger la page) ne redonne pas d'essais à une vidéo rejouée.
challenge_guard = ChallengeGuard()
# L'écriture en base part dans un thread dédié : un Supabase lent ne ralentit pas la vidéo.
_db_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="db")


def decode_frame(data: str):
    """data URL 'data:image/jpeg;base64,...' -> image BGR (ou None si invalide)."""
    if "," not in data or len(data) > MAX_FRAME_BYTES * 4 // 3 + 100:
        return None
    try:
        raw = base64.b64decode(data.split(",", 1)[1], validate=True)
    except (binascii.Error, ValueError):
        return None
    return cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)


def _log_if_needed(result: dict, repo) -> bool:
    """Enregistre un pointage ou une alerte si nécessaire. Retourne True si un
    pointage vient d'être créé (le scanner l'affiche alors dans son journal)."""
    if result["liveness"] == SPOOF_STATUS:
        if gate.should_log_spoof(result["track_id"]):
            # On garde l'identité visée par la fraude ("Inconnu" si personne n'est reconnu).
            _db_pool.submit(_write_log, repo, result["raw_identity"], SPOOF_STATUS, result["similarity"],
                            result.get("raw_person_id"))
        return False
    if not result["confirmed"] or not gate.should_log_entry(result["person_id"] or result["identity"]):
        return False
    _db_pool.submit(_write_log, repo, result["identity"], result["liveness"], result["similarity"],
                    result.get("person_id"))
    return True


def _write_log(repo, name, liveness, similarity, person_id):
    """Thread d'écriture : base locale d'abord, puis Supabase (renvoyé plus tard si indisponible)."""
    try:
        repo.record(name, liveness, similarity, person_id=person_id)
        print(f"[DB] {'ALERTE fraude' if liveness == SPOOF_STATUS else 'Pointage'} enregistré(e) : "
              f"{name} ({similarity:.2f})")
    except Exception as exc:
        print(f"[DB] Échec d'enregistrement du pointage {name} : {exc}")


async def websocket_endpoint(websocket: WebSocket, engine, repo):
    global _open_scanners
    await websocket.accept()
    if not (auth.is_authenticated(websocket) and auth.same_origin(websocket)):
        # Fermé APRÈS accept() : sinon le navigateur ne voit qu'un code 1006
        # générique et ne peut pas renvoyer vers la page de connexion.
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    if _open_scanners >= MAX_SCANNERS:
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER, reason="trop de scanners ouverts")
        return
    _open_scanners += 1
    tracker = FaceTracker(guard=challenge_guard)
    print("[WS] Client connecté.")

    def process(frame):
        t0 = time.perf_counter()
        results = tracker.update(engine.analyze(frame))
        for r in results:
            r["logged"] = _log_if_needed(r, repo)
        return results, (time.perf_counter() - t0) * 1000

    try:
        last_frame = 0.0
        while True:
            data = await websocket.receive_text()
            if not auth.is_authenticated(websocket):
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                return
            wait = last_frame + MIN_FRAME_INTERVAL_S - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            last_frame = time.monotonic()
            frame = decode_frame(data)
            if frame is None:
                await websocket.send_json({"faces": [], "error": "image invalide"})
                continue
            try:
                results, ms = await asyncio.to_thread(process, frame)
                await websocket.send_json({"faces": results, "processing_ms": round(ms, 1),
                                           "frame_size": [int(frame.shape[1]), int(frame.shape[0])]})
            except WebSocketDisconnect:
                raise
            except Exception as exc:
                # Une frame qui plante ne ferme pas la connexion : le flux continue.
                print(f"[WS] Erreur sur une frame (ignorée) : {exc}")
                await websocket.send_json({"faces": [], "error": "erreur de traitement"})
    except WebSocketDisconnect:
        print("[WS] Client déconnecté.")
    finally:
        _open_scanners -= 1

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
  - la connexion exige une session opérateur et une origine de ce site.
"""

import asyncio
import base64
import binascii
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from fastapi import WebSocket, WebSocketDisconnect, status

import auth
from core import config
from core.tracking import FaceTracker
from database.crud import log_attendance
from engine.attendance import SPOOF_STATUS, AttendanceGate

MAX_FRAME_BYTES = 2_000_000
gate = AttendanceGate(window_seconds=config.ATTENDANCE_WINDOW_MINUTES * 60)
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


def _log_if_needed(result: dict) -> bool:
    """Enregistre un pointage ou une alerte si nécessaire. Retourne True si un
    pointage vient d'être créé (le scanner l'affiche alors dans son journal)."""
    if result["liveness"] == SPOOF_STATUS:
        if gate.should_log_spoof(result["track_id"]):
            # On garde l'identité visée par la fraude ("Inconnu" si personne n'est reconnu).
            _db_pool.submit(_write_log, result["raw_identity"], SPOOF_STATUS, result["similarity"])
        return False
    if not result["confirmed"] or not gate.should_log_entry(result["identity"]):
        return False
    _db_pool.submit(_write_log, result["identity"], result["liveness"], result["similarity"])
    return True


def _write_log(name, liveness, similarity):
    try:
        log_attendance(user_name=name, liveness_status=liveness, confidence_score=similarity)
        print(f"[DB] {'ALERTE fraude' if liveness == SPOOF_STATUS else 'Pointage'} enregistré(e) : "
              f"{name} ({similarity:.2f})")
    except Exception as exc:
        print(f"[DB] Supabase indisponible, pointage gardé en CSV local : {exc}")


async def websocket_endpoint(websocket: WebSocket, engine):
    await websocket.accept()
    if not (auth.is_authenticated(websocket) and auth.same_origin(websocket)):
        # Fermé APRÈS accept() : sinon le navigateur ne voit qu'un code 1006
        # générique et ne peut pas renvoyer vers la page de connexion.
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    tracker = FaceTracker()
    print("[WS] Client connecté.")

    def process(frame):
        t0 = time.perf_counter()
        results = tracker.update(engine.analyze(frame))
        for r in results:
            r["logged"] = _log_if_needed(r)
        return results, (time.perf_counter() - t0) * 1000

    try:
        while True:
            data = await websocket.receive_text()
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

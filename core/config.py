"""
Configuration centrale du projet.

Tous les chemins sont calculés à partir de l'emplacement de ce fichier :
le projet fonctionne donc quel que soit le dossier depuis lequel on lance
les scripts (avant, `../models/...` ne marchait que depuis src/ ou web/).

Chaque paramètre peut être surchargé par une variable d'environnement
(pratique pour Docker ou pour tester un autre seuil sans toucher au code).
"""

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent

DATASET_DIR = Path(os.getenv("FACE_DATASET_DIR", ROOT_DIR / "dataset"))
TEST_DATASET_DIR = Path(os.getenv("FACE_TEST_DATASET_DIR", ROOT_DIR / "dataset_test_externe"))
MODELS_DIR = Path(os.getenv("FACE_MODELS_DIR", ROOT_DIR / "models"))
# Base locale : personnes, embeddings (biométrie, reste sur cette machine), pointages.
LOCAL_DB_PATH = Path(os.getenv("FACE_LOCAL_DB_PATH", MODELS_DIR / "faceguard.sqlite3"))
# Ancienne base .npz : importée automatiquement dans LOCAL_DB_PATH si celle-ci est vide.
ENCODINGS_PATH = Path(os.getenv("FACE_ENCODINGS_PATH", MODELS_DIR / "encodings_arcface.npz"))
DOCS_DIR = Path(os.getenv("FACE_DOCS_DIR", ROOT_DIR / "docs"))
UNKNOWN_DIR = DOCS_DIR / "unknown_faces"
# Ancien journal CSV des pointages : importé avec la base .npz.
RECOGNITION_LOG = DOCS_DIR / "recognition_log.csv"

# --- Modèle ---------------------------------------------------------------
MODEL_NAME = os.getenv("FACE_MODEL_NAME", "buffalo_l")
# 640 = détecte les petits visages (loin de la caméra) ; 320 = ~3x plus rapide sur CPU.
DET_SIZE = int(os.getenv("FACE_DET_SIZE", "640"))
USE_GPU = os.getenv("FACE_USE_GPU", "0") == "1"

# --- Identification -------------------------------------------------------
# Similarité cosinus minimale pour accepter une identité (plus haut = plus strict).
# Valeur à justifier avec src/04_evaluate.py (courbe FAR/FRR).
THRESHOLD = float(os.getenv("FACE_THRESHOLD", "0.45"))
KNN_K = int(os.getenv("FACE_KNN_K", "3"))

# --- Suivi temporel / anti-spoofing ---------------------------------------
SMOOTHING = int(os.getenv("FACE_SMOOTHING", "15"))
LIVENESS_ENABLED = os.getenv("FACE_LIVENESS", "1") == "1"
# 1) Défi aléatoire (épreuve active, anti-rejeu) : position `a` du nez dans le repère
#    (yeux, bouche). Constante pour une photo plate quoi qu'on en fasse, elle varie
#    quand une vraie tête tourne (+ vers la gauche de la personne, − vers sa droite).
#    Le scanner demande une suite de côtés tirée au sort (« gauche », « droite »...),
#    chacun après une attente de durée aléatoire : une vidéo enregistrée à l'avance ne
#    peut ni connaître l'ordre ni suivre le rythme des consignes (core/tracking.py).
#    Une étape est validée quand `a` (médiane des 3 dernières images) s'écarte de la
#    position de face d'au moins LIVENESS_CHALLENGE_TURN, du bon côté ; même seuil que
#    les poses « Gauche » / « Droite » de l'enrôlement (ENROLL_TURN), calibré par
#    scripts/calibrer_vivacite.py : aucune fausse rotation d'une photo bougée dans tous
#    les sens dès 0.20 (2 visages x ~145 images ; échantillon encore petit).
LIVENESS_CHALLENGE_STEPS = int(os.getenv("FACE_LIVENESS_CHALLENGE_STEPS", "3"))
LIVENESS_CHALLENGE_TURN = float(os.getenv("FACE_LIVENESS_CHALLENGE_TURN", "0.30"))
LIVENESS_CHALLENGE_TIMEOUT = float(os.getenv("FACE_LIVENESS_CHALLENGE_TIMEOUT", "4"))  # s par étape
# Échecs (mauvais côté, ou tête tournée avant la consigne) : au 2e sur une même piste,
# alerte de fraude ; au 3e en 10 min pour une même identité, plus aucune validation de
# cette identité pendant 10 min (tous scanners confondus) : on ne peut pas retenter
# une vidéo jusqu'à tomber sur la bonne suite.
LIVENESS_CHALLENGE_MAX_FAILURES = int(os.getenv("FACE_LIVENESS_CHALLENGE_MAX_FAILURES", "2"))
LIVENESS_LOCKOUT_FAILURES = int(os.getenv("FACE_LIVENESS_LOCKOUT_FAILURES", "3"))
LIVENESS_LOCKOUT_MINUTES = float(os.getenv("FACE_LIVENESS_LOCKOUT_MINUTES", "10"))
# Même critère à l'ENRÔLEMENT par caméra : étendue (max - min) de `a` sur les photos
# prises à la caméra, poses « Gauche » et « Droite » comprises. Mesuré sur des
# enrôlements de 8 photos : photo plate au plus 0.41, vraie tête 0.77 à 1.22.
ENROLL_PARALLAX = float(os.getenv("FACE_ENROLL_PARALLAX", "0.50"))
# Côté navigateur : décalage minimal de `a` (par rapport à la photo de face) avant
# de prendre la photo des poses « Gauche » / « Droite ».
ENROLL_TURN = float(os.getenv("FACE_ENROLL_TURN", "0.30"))
# 2) Modèle d'InsightFace (liveness.onnx) en VETO seulement : sur une image webcam
#    (visage ~100 px, JPEG), il a donné 0.91 à une photo sur téléphone contre 0.95
#    à un vrai visage — inutilisable comme juge, utile contre les fraudes grossières.
#    Décision sur la médiane des N dernières images (17 % des vrais visages du
#    dataset passent sous 0.95 sur une image seule).
LIVENESS_MODEL = os.getenv("FACE_LIVENESS_MODEL", "1") == "1"
LIVENESS_WINDOW = int(os.getenv("FACE_LIVENESS_WINDOW", "7"))
LIVENESS_SPOOF_THRESHOLD = float(os.getenv("FACE_LIVENESS_SPOOF", "0.50"))  # médiane <  : fraude

# --- Pointages ------------------------------------------------------------
# Une personne n'est pointée qu'une fois par fenêtre (avant : toutes les 10 s,
# soit 6 pointages pour une minute passée devant la caméra).
ATTENDANCE_WINDOW_MINUTES = float(os.getenv("FACE_ATTENDANCE_WINDOW_MINUTES", "30"))
# Fuseau horaire qui définit « aujourd'hui » dans le tableau de bord
# (ex. "Africa/Abidjan"). Vide = fuseau du serveur.
TIMEZONE = os.getenv("FACE_TIMEZONE", "")

# --- Conservation des données personnelles (RGPD) ----------------------------
# Les pointages (nom, heure) sont effacés après ce nombre de jours, en local et
# dans Supabase. 0 = conservés sans limite.
ATTENDANCE_RETENTION_DAYS = float(os.getenv("FACE_ATTENDANCE_RETENTION_DAYS", "90"))
# Journal des actions de l'administrateur (qui a enrôlé, renommé, retiré qui).
AUDIT_RETENTION_DAYS = float(os.getenv("FACE_AUDIT_RETENTION_DAYS", "365"))

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")

UNKNOWN_LABEL = "Inconnu"
SPOOF_LABEL = "FRAUDE DETECTEE"

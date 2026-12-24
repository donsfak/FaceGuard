# Image de la plateforme web (API FastAPI + interface React compilée).
# À construire depuis la RACINE du projet :
#   docker build -t faceguard -f web/Dockerfile .
#   docker run -p 8001:8001 --env-file web/.env \
#     -v "$PWD/models:/app/models" -v "$PWD/dataset:/app/dataset" -v "$PWD/docs:/app/docs" faceguard
# web/.env doit définir FACEGUARD_ADMIN_PASSWORD (et FACEGUARD_SECRET_KEY).
# --- Étape 1 : compilation de l'interface React (frontend/ -> web/spa/) ------------
FROM node:22-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- Étape 2 : serveur Python ----------------------------------------------------------
FROM python:3.12-slim

# build-essential : compilation de l'extension C++ d'insightface
# libgl1 / libglib2.0-0 : dépendances système d'OpenCV
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Versions exactes de toutes les dépendances (fichier généré par
# scripts/verrouiller_dependances.py et audité par la CI) : image reproductible.
COPY web/requirements-lock.txt /app/web/requirements-lock.txt
RUN pip install --no-cache-dir -r /app/web/requirements-lock.txt

# Pré-téléchargement des modèles buffalo_l dans l'image (sinon ~280 Mo au 1er démarrage)
RUN python -c "from insightface.app import FaceAnalysis; FaceAnalysis(name='buffalo_l', allowed_modules=['detection','recognition'], providers=['CPUExecutionProvider'])"
# Modèle de vivacité (veto anti-fraude, 1,5 Mo, SHA-256 vérifié) : sans lui, un
# conteneur hors ligne démarrerait sans veto.
RUN python -c "from insightface.addons.catalog import ensure_addon; ensure_addon('liveness')"

COPY core /app/core
COPY web /app/web
COPY --from=frontend /app/web/spa /app/web/spa

# Les données biométriques (models/, dataset/) ne sont JAMAIS copiées dans l'image :
# elles sont montées en volume (voir la commande docker run ci-dessus). Une image
# poussée sur un registre ne contient donc aucun visage.
# Le serveur tourne sous un utilisateur sans privilèges ; les modèles InsightFace
# téléchargés plus haut (dans /root/.insightface) lui sont rendus lisibles.
RUN useradd --create-home --uid 1000 faceguard \
    && mkdir -p /app/models /app/dataset /app/docs \
    && mv /root/.insightface /home/faceguard/.insightface \
    && chown -R faceguard:faceguard /app/models /app/dataset /app/docs /home/faceguard/.insightface
USER faceguard

WORKDIR /app/web
EXPOSE 8001
# --ws-max-size : une image du scanner fait ~100 Ko ; au-delà de 3 Mo, la connexion est refusée.
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8001", "--ws-max-size", "3000000"]

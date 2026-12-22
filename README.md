# FaceGuard — Détection et reconnaissance faciale en temps réel

Système qui capte le flux d'une webcam, détecte tous les visages présents, reconnaît
les personnes enregistrées et affiche un cadre et leur nom au-dessus de chaque visage
(ou « Inconnu »). Deux interfaces : une fenêtre OpenCV (scripts `src/`) et une
plateforme web avec tableau de bord de présence (`web/`).

> 📄 **Rapport de projet complet (PDF, 14 pages)** : [`docs/FaceGuard_rapport_projet.pdf`](docs/FaceGuard_rapport_projet.pdf) — toutes les étapes, des choix techniques à l'évaluation.

## Résultats (dataset de 5 personnes, seuil 0.45)

| Test | Résultat |
|---|---|
| Personnes connues, photos d'une autre séance | 12 / 12 bien reconnues |
| Personnes connues, leave-one-out | 97 / 97 |
| Personnes absentes de la base → « Inconnu » | 109 / 109, 0 faux positif |
| Equal Error Rate (comparaison de paires) | 0,10 % |

Détails, graphiques et temps de traitement : [`docs/evaluation_report.md`](docs/evaluation_report.md)
(régénéré par `python src/04_evaluate.py`).

## Captures d'écran

Les visages ont été pixelisés dans ces captures (données personnelles).

| Scanner en direct | Enrôlement guidé |
|---|---|
| ![Scanner](docs/screenshots/scanner.png) | ![Enrôlement](docs/screenshots/enrolement.png) |
| **Tableau de bord** | **Personnes enregistrées** |
| ![Tableau de bord](docs/screenshots/tableau_de_bord.png) | ![Personnes](docs/screenshots/personnes.png) |

Courbes d'évaluation : `docs/similarity_distribution.png` (les deux distributions de similarité
sont bien séparées) et `docs/threshold_tradeoff.png` (compromis FAR / FRR selon le seuil).

![Distribution des similarités](docs/similarity_distribution.png)

## Fonctionnement

```
Webcam -> image -> SCRFD (détection + 5 points clés) -> alignement 112x112
       -> ArcFace (embedding 512-D, norme 1) -> FAISS (k plus proches voisins)
       -> vote k-NN + seuil de similarité -> lissage sur plusieurs images -> affichage
```

- **Détection vs reconnaissance** : SCRFD répond à « où sont les visages ? », ArcFace
  et la comparaison répondent à « à qui appartient ce visage ? ».
- **Embedding** : ArcFace transforme un visage en un vecteur de 512 nombres. Deux photos
  de la même personne donnent des vecteurs proches, deux personnes différentes des
  vecteurs éloignés.
- **Similarité cosinus** : les vecteurs sont normalisés, donc leur produit scalaire est
  le cosinus de leur angle (1 = identiques, 0 = sans rapport). FAISS le calcule pour toute
  la base en une fraction de milliseconde.
- **Seuil** : au-dessus de 0.45 on accepte l'identité, en dessous on répond « Inconnu ».
  Sur nos données, deux personnes différentes ne dépassent jamais 0.34 et la même personne
  descend rarement sous 0.45 (voir `docs/similarity_distribution.png`).
- **Vote k-NN (k=3)** : l'identité doit être confirmée par plusieurs voisins, ce qui limite
  les faux positifs dus à une seule photo trompeuse.
- **Lissage temporel** : chaque visage est suivi d'une image à l'autre ; le nom affiché
  est le vote majoritaire des 15 dernières prédictions.
- **Anti-fraude (vivacité)** : une photo est plate, une tête est en 3D. Le nez est exprimé
  dans le repère (yeux, bouche) : ces coordonnées ne changent pas quand on déplace,
  tourne ou incline une photo (invariance affine), mais varient quand une vraie tête
  tourne. Le scanner demande donc « tournez la tête » (épreuve active) et ne pointe
  qu'une fois ce relief observé : sur des fenêtres de 20 images, une photo bougée dans
  tous les sens (simulée : inclinaison, rotation, distance, JPEG) n'a jamais franchi le
  seuil de 0,40 (6 visages × 3 000 fenêtres ; 0,02 % à 0,35), alors qu'une vraie tête qui
  tourne atteint 0,5 à 0,85. Le statut est recalculé en continu, et remis à zéro si l'identité change sur
  une piste (photo présentée par un inconnu).
  **À l'enrôlement par caméra**, les poses « Gauche » et « Droite » ne sont photographiées
  que si la tête a vraiment tourné (décalage ≥ 0,30 par rapport à la photo de face, dans
  des sens opposés), et le serveur refuse un enrôlement dont les photos caméra ont une
  étendue < 0,50 (photo plate : 0,41 au plus mesuré ; vraie tête : 0,77 à 1,22). Les
  photos importées en sont exemptées (fichiers fournis par l'opérateur connecté).
  Le modèle `liveness.onnx` d'InsightFace (≥ 2.2) sert de **veto** contre les fraudes
  grossières (médiane des 7 dernières images < 0,50) ; il n'est pas utilisé comme juge
  principal car, sur une image webcam, il a donné 0,91 à une photo sur téléphone contre
  0,95 à un vrai visage. Calibration : `python scripts/calibrer_vivacite.py`.

## Installation

Python 3.10 à 3.12 conseillé.

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt          # scripts src/ (webcam, encodage, évaluation)
pip install -r web/requirements.txt      # plateforme web
```

Les modèles InsightFace `buffalo_l` (~280 Mo) sont téléchargés automatiquement au premier lancement.

## Utilisation

```bash
# 1. Photographier une personne (qui a donné son accord) : 20 photos, une seule personne dans le champ
python src/01_capture_dataset.py --name marie --count 20

# 2. Construire la base de visages -> models/faceguard.sqlite3 (copie .bak avant remplacement)
python src/02_encode_faces.py

# 3. Reconnaissance temps réel (q = quitter, s = capture, l = anti-spoofing on/off)
python src/03_recognize_webcam.py
python src/03_recognize_webcam.py --det-size 320 --no-liveness   # PC lent / démo sans anti-spoofing

# 4. Évaluation complète -> docs/evaluation_report.md
python src/04_evaluate.py
```

Tests par condition (face, tête tournée, éclairage, plusieurs personnes, inconnus) :
suivre [`docs/protocole_tests.md`](docs/protocole_tests.md), puis relancer `04_evaluate.py`.

### Plateforme web

L'interface est une application **React + TypeScript** (dossier `frontend/`, compilée par
Vite) servie par l'API FastAPI sur la même adresse. À compiler une fois (Node.js 20+), puis
après chaque modification de `frontend/` :

```bash
cd frontend && npm ci && npm run build && cd ..
cd web
uvicorn app:app --host 127.0.0.1 --port 8001
```

Pour développer l'interface avec rechargement instantané : laisser uvicorn tourner, puis
`cd frontend && npm run dev` et ouvrir http://localhost:5173 (l'API, `/health` et le
WebSocket sont relayés vers le port 8001).

| Page | Rôle |
|---|---|
| `/` | tableau de bord : pointages, présents du jour, tentatives suspectes |
| `/scanner` | reconnaissance en direct (webcam du navigateur) |
| `/register` | enrôlement d'une personne : 8 à 10 photos, caméra guidée et/ou import |
| `/people` | personnes connues : recherche, renommage, retrait |
| `/login` | connexion de l'opérateur, exigée par toutes les autres pages |

**Connexion** : deux rôles, chacun avec son mot de passe dans `web/.env` (sans mot de passe
admin, un mot de passe temporaire est généré et affiché dans la console à chaque démarrage) :

| Rôle | Peut |
|---|---|
| **admin** (`FACEGUARD_ADMIN_PASSWORD`) | tout : enrôler, renommer, retirer, consulter, scanner |
| **lecteur** (`FACEGUARD_VIEWER_PASSWORD`, facultatif) | tableau de bord, liste des personnes, scanner (poste de pointage) |

Le rôle est vérifié par le serveur (403 sinon) ; l'interface masque en plus ce que le
lecteur ne peut pas faire.

```
FACEGUARD_ADMIN_PASSWORD=un-mot-de-passe-long
FACEGUARD_VIEWER_PASSWORD=un-autre-mot-de-passe        # facultatif : compte lecteur
FACEGUARD_SECRET_KEY=une-longue-chaine-aleatoire   # garde les sessions valides après un redémarrage
FACEGUARD_SECURE_COOKIES=1                         # uniquement derrière HTTPS
```

La session est un cookie signé (HttpOnly, SameSite=Strict, 12 h). Les requêtes qui modifient
des données doivent venir du site lui-même (protection CSRF), le flux WebSocket vérifie la
session et l'origine, et 5 mots de passe faux en 5 minutes bloquent temporairement l'adresse IP.

**Pointages** : une personne reconnue n'est pointée qu'une fois par fenêtre de 30 minutes
(`FACE_ATTENDANCE_WINDOW_MINUTES`). Chaque tentative de fraude (photo, écran) crée une alerte,
une seule par visage suivi. Les statistiques du tableau de bord portent sur toute la journée,
dans le fuseau `FACE_TIMEZONE` (par défaut celui du serveur).

**Enrôlement** : il faut entre **8 et 10 photos** par personne, obtenues de deux façons
combinables :

- **caméra** : 8 poses guidées (face, gauche, droite, menton haut, menton bas, sourire,
  tête penchée, plus proche), plus 2 facultatives. Chaque photo n'est prise que si le visage
  est seul, assez grand, net et éclairé ;
- **import** : photos choisies dans ses fichiers (JPEG, PNG ou WebP). Elles sont réduites
  dans le navigateur puis vérifiées une par une ; une photo sans visage, floue, trop sombre
  ou avec plusieurs visages de taille comparable est refusée avec la raison (une personne
  loin en arrière-plan est tolérée).

Chaque photo peut être retirée avant l'enregistrement. Le serveur vérifie ensuite que les
photos montrent toutes la même personne (au moins 6 exploitables) et que ce visage n'est
pas déjà enregistré sous un autre nom. Saisir le nom d'une personne existante complète son
profil, après vérification que les photos lui ressemblent.

**Stockage des données** :

| Donnée | Où | Pourquoi |
|---|---|---|
| Personnes (identifiant stable + nom) | base locale **et** Supabase | le nom peut changer sans perdre l'historique |
| Embeddings de visage, miniatures | base locale uniquement (`models/faceguard.sqlite3`) | données biométriques (RGPD art. 9) : jamais envoyées dans le cloud |
| Pointages et alertes | base locale, puis Supabase | une coupure réseau ne perd rien : les pointages en attente sont renvoyés automatiquement |

Au premier démarrage, l'ancienne base `models/encodings_arcface.npz` et le journal
`docs/recognition_log.csv` sont importés automatiquement (ou à la main :
`python scripts/migrer_base_locale.py`). Les fichiers d'origine ne sont pas modifiés.

Une personne peut être renommée (`POST /api/people/{id}/rename`) : ses embeddings, sa
miniature et ses pointages passés la suivent, car tout est rattaché à son identifiant.

Supabase est **optionnel** : sans `web/.env`, tout reste dans la base locale. Pour l'activer :

1. Dans Supabase, *SQL Editor*, exécuter [`docs/supabase_setup.sql`](docs/supabase_setup.sql) :
   crée les tables `persons` et `attendance_logs` et active la **Row Level Security**
   (relançable sans risque sur une base créée par une version précédente).
2. Créer `web/.env` avec la clé **service_role** (secrète, jamais dans le navigateur ni sur GitHub) :

   ```
   SUPABASE_URL=https://votre-projet.supabase.co
   SUPABASE_KEY=votre-cle-service-role
   ```
3. Vérifier avec le même Python que le serveur : `python scripts/diagnostic_supabase.py`.

Si Supabase n'est pas utilisé, le tableau de bord en affiche la raison.

Pour utiliser le scanner depuis un autre appareil que le serveur, le navigateur exige
HTTPS pour accéder à la caméra (sauf sur `localhost`).

### Docker

```bash
docker build -t faceguard -f web/Dockerfile .
docker run -p 8001:8001 --env-file web/.env \
  -v "$PWD/models:/app/models" -v "$PWD/dataset:/app/dataset" -v "$PWD/docs:/app/docs" faceguard
```

L'image ne contient **aucune donnée biométrique** : `models/` et `dataset/` sont montés en
volume, jamais copiés. Le serveur y tourne sous un utilisateur sans privilèges.

### Réglages

Tous les paramètres sont dans `core/config.py` et peuvent être changés par variable
d'environnement : `FACE_THRESHOLD`, `FACE_DET_SIZE`, `FACE_KNN_K`, `FACE_SMOOTHING`,
`FACE_LIVENESS=0`, `FACE_USE_GPU=1`, `FACE_ATTENDANCE_WINDOW_MINUTES`, `FACE_TIMEZONE`,
`FACE_LIVENESS_PARALLAX`, `FACE_LIVENESS_PARALLAX_WINDOW`, `FACE_LIVENESS_MODEL=0`
(sans veto du modèle), `FACE_LIVENESS_SPOOF`, `FACE_LIVENESS_WINDOW`.

### Tests et qualité

```bash
pip install -r requirements-dev.txt   # sans insightface : les tests utilisent un faux détecteur
ruff check .
pytest
cd frontend && npm run typecheck && npm test   # TypeScript strict + Vitest
```

La CI GitHub (`.github/workflows/ci.yml`) lance tout cela, plus la compilation de
l'interface, à chaque push et pull request.

## Organisation du code

```
core/                   cœur IA partagé par les scripts et le web
  config.py             chemins et paramètres
  engine.py             InsightFace + FAISS : détection, embedding, identification par personne
  store.py              base locale SQLite : personnes, embeddings, miniatures, pointages
  attendance.py         règles de pointage (fenêtre, alertes, statistiques du jour)
  migration.py          import de l'ancienne base .npz et du journal CSV
  tracking.py           suivi des visages, vote temporel, vivacité (modèle ou géométrique)
  drawing.py            affichage OpenCV (nom au-dessus du visage)
src/                    01 capture · 02 encodage · 03 webcam · 04 évaluation
web/                    API FastAPI ; sert web/spa/ (interface compilée)
  app.py                assemblage : démarrage, middlewares, routeurs, erreurs métier -> HTTP
  auth.py               session, rôles admin / lecteur, CSRF, limitation des essais
  routers/              routes par domaine : session, people, enrollment, attendance, system
  services/             règles métier sans FastAPI : enrôlement, personnes, tableau de bord
  engine/stream.py      WebSocket du scanner ; database/crud.py : synchronisation Supabase
frontend/               interface React + TypeScript (Vite) : src/pages, src/components,
                        src/hooks (caméra, session), src/api (client typé de l'API)
tests/                  tests pytest (moteur, suivi, pointages, API et sécurité)
dataset/<personne>/     photos de référence (non versionnées : données personnelles)
dataset_test_externe/   photos prises un autre jour, pour l'évaluation
models/                 base locale faceguard.sqlite3 (non versionnée : données biométriques)
docs/                   rapport d'évaluation, graphiques, journal des pointages
```

## Qualité du dataset : ce que l'analyse a montré

- 66 photos sur 100 contiennent plusieurs visages (personnes en arrière-plan).
- Avec la règle « garder le plus grand visage », 11 embeddings de l'ancienne base
  appartenaient à une autre personne. L'un des vecteurs « kadi » était en réalité le visage
  d'oyetola : si oyetola était absente de la base, elle était reconnue comme kadi 20 fois
  sur 20.
- L'encodage choisit maintenant, dans chaque photo, le visage cohérent avec les autres
  photos de la personne, et signale les photos inexploitables. La capture n'enregistre
  plus que les images avec un seul visage.

## Limites

- Anti-fraude : le relief est mesuré sur des photos déformées par calcul ; il reste à le
  confirmer avec de vraies photos et écrans filmés par la webcam du poste
  (`docs/protocole_tests.md`, §5). Une **vidéo** de la personne qui tourne la tête, un
  masque 3D ou une impression pliée ont du relief et ne sont pas couverts par ce critère
  (le veto du modèle peut en attraper une partie).
- Petit dataset (5 personnes, une ou deux séances) : les chiffres sont encourageants mais
  pas statistiquement solides. Il faudrait plus de personnes et d'autres conditions
  (éclairage, lunettes, masque, âge).
- Visages très tournés, flous ou trop petits (< ~40 px) : non détectés ou mal reconnus.
- Sur CPU, l'analyse de chaque image prend plusieurs centaines de ms selon la machine
  (voir le rapport) : utiliser `--det-size 320` ou `--process-every-n 2` si besoin.
- Biais possibles des modèles pré-entraînés selon les populations peu représentées dans
  leurs données d'entraînement.
- Données biométriques : consentement obligatoire, photos et embeddings à ne pas publier
  (exclus par `.gitignore`), droit de retrait via la page `/people`.

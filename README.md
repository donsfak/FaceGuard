# FaceGuard — Détection et reconnaissance faciale en temps réel

Système de contrôle d'accès par reconnaissance faciale : il capte le flux d'une webcam,
détecte tous les visages présents, reconnaît les personnes enregistrées, affiche un cadre
et leur nom au-dessus de chaque visage (ou « Inconnu »), vérifie qu'il s'agit d'un vrai
visage et non d'une photo, puis enregistre les pointages.

Deux interfaces partagent le même cœur IA (`core/`) :

- une **plateforme web** (API FastAPI + interface React) : scanner, enrôlement guidé,
  tableau de bord de présence, gestion des personnes, deux rôles (admin / lecteur) ;
- des **scripts** en ligne de commande (`src/`) : capture du dataset, encodage,
  reconnaissance dans une fenêtre OpenCV, évaluation.

> 📄 **Rapport de projet complet (PDF, 16 pages, mis à jour avec la refonte de décembre 2026)** : [`docs/FaceGuard_rapport_projet.pdf`](docs/FaceGuard_rapport_projet.pdf) — toutes les étapes, des choix techniques à l'évaluation.

## Sommaire

- [Résultats](#résultats)
- [Captures d'écran](#captures-décran)
- [Démarrage rapide](#démarrage-rapide)
- [Fonctionnement](#fonctionnement)
- [Anti-fraude (vivacité)](#anti-fraude-vivacité)
- [Plateforme web](#plateforme-web)
- [Scripts en ligne de commande](#scripts-en-ligne-de-commande)
- [Données et confidentialité](#données-et-confidentialité)
- [Réglages](#réglages)
- [Docker](#docker)
- [Tests et qualité](#tests-et-qualité)
- [Organisation du code](#organisation-du-code)
- [Limites](#limites)

## Résultats

Évaluation sur un dataset de 5 personnes, seuil de similarité 0.45 :

| Test | Résultat |
|---|---|
| Personnes connues, photos d'une autre séance | 12 / 12 bien reconnues |
| Personnes connues, leave-one-out | 97 / 97 |
| Personnes absentes de la base → « Inconnu » | 109 / 109, 0 faux positif |
| Equal Error Rate (comparaison de paires) | 0,10 % |

Détails, graphiques et temps de traitement : [`docs/evaluation_report.md`](docs/evaluation_report.md)
(régénéré par `python src/04_evaluate.py`). Les distributions de similarité sont bien
séparées (`docs/similarity_distribution.png`) ; le compromis FAR / FRR selon le seuil est
dans `docs/threshold_tradeoff.png`.

![Distribution des similarités](docs/similarity_distribution.png)

## Captures d'écran

Les visages ont été pixelisés dans ces captures (données personnelles).

| Scanner en direct | Enrôlement guidé |
|---|---|
| ![Scanner](docs/screenshots/scanner.png) | ![Enrôlement](docs/screenshots/enrolement.png) |
| **Tableau de bord** | **Personnes enregistrées** |
| ![Tableau de bord](docs/screenshots/tableau_de_bord.png) | ![Personnes](docs/screenshots/personnes.png) |

## Démarrage rapide

> Avant d’exécuter FaceGuard, demandez l’autorisation écrite de donsfak conformément à la [licence propriétaire](LICENSE).

Prérequis : Python 3.12, Node.js 22 (pour compiler l'interface ; `nvm use` le choisit grâce à `.nvmrc`, et `npm ci` refuse une version trop ancienne), une webcam.

```bash
# 1. Dépendances Python (dans un environnement virtuel)
python3 -m venv ~/.venvs/faceguard && source ~/.venvs/faceguard/bin/activate
pip install -r web/requirements-lock.txt      # versions exactes, auditées par la CI

# 2. Interface web (à recompiler après chaque modification de frontend/)
cd frontend && npm ci && npm run build && cd ..

# 3. Mot de passe administrateur (et, si besoin, Supabase : voir plus bas)
#    (12 caractères minimum ; généré ici au hasard, à noter)
echo "FACEGUARD_ADMIN_PASSWORD=$(python -c 'import secrets; print(secrets.token_urlsafe(16))')" >> web/.env
echo "FACEGUARD_SECRET_KEY=$(python -c 'import secrets; print(secrets.token_urlsafe(32))')" >> web/.env

# 4. Lancement
cd web && uvicorn app:app --host 127.0.0.1 --port 8001 --ws-max-size 3000000
```

Ouvrir http://127.0.0.1:8001, se connecter, enrôler une personne (page **Enrôler**), puis
ouvrir le **Scanner**. Les modèles InsightFace `buffalo_l` (~280 Mo) et le modèle de
vivacité (1,5 Mo, empreinte SHA-256 vérifiée) sont téléchargés au premier lancement.

Le navigateur n'autorise la caméra qu'en HTTPS, sauf sur `localhost` / `127.0.0.1` :
pour utiliser le scanner depuis un autre appareil, servir la plateforme en HTTPS.

## Fonctionnement

```
Webcam -> image -> SCRFD (détection + 5 points clés) -> alignement 112x112
       -> ArcFace (embedding 512-D, norme 1) -> FAISS (k plus proches voisins)
       -> vote k-NN + seuil de similarité -> suivi et vote sur plusieurs images
       -> épreuve de vivacité -> affichage + pointage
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
- **Suivi temporel** : chaque visage est suivi d'une image à l'autre ; le nom affiché
  est le vote majoritaire des 15 dernières prédictions.
- **Identité stable** : chaque personne a un identifiant (UUID) indépendant de son nom.
  On peut la renommer sans perdre ses embeddings ni son historique de pointages.

## Anti-fraude (vivacité)

Le risque principal d'un contrôle d'accès facial est la **photo** (ou l'écran) présentée
à la caméra. FaceGuard combine deux mécanismes :

**1. Le défi aléatoire (critère principal).** Une photo est plate, une tête est en 3D. Le
nez est exprimé dans le repère formé par les yeux et la bouche : ces coordonnées ne
changent pas quand on déplace, tourne ou incline une photo (invariance affine), mais
varient quand une vraie tête tourne — dans un sens vers la gauche de la personne, dans
l'autre vers sa droite.

Le scanner demande une **suite de côtés tirée au sort** (3 étapes, par exemple « droite,
gauche, droite »), avec une flèche du bon côté de l'écran :

1. **« Regardez la caméra »** : la position de face est mesurée, tête stable ;
2. à chaque étape, après une **attente de durée aléatoire** (0,3 à 1 s) tête de face,
   **« Tournez la tête vers votre gauche / droite »** : le bon côté valide l'étape ;
3. **« Revenez face à la caméra »** avant l'étape suivante.

Tourner du mauvais côté, ou avant la consigne, est un **échec** ; ne rien faire pendant 4 s
relance simplement un nouveau défi. Au 2ᵉ échec sur un même visage suivi : **alerte de
fraude**. Au 3ᵉ échec en 10 minutes pour une même identité, elle ne peut plus être validée
pendant 10 minutes, **sur tous les scanners** : impossible de rejouer une vidéo jusqu'à
tomber sur la bonne suite.

Pourquoi un défi : l'ancien critère (« tournez la tête à gauche puis à droite », relief
observé) était trompé par une **vidéo** de la personne qui tourne la tête, passée sur un
téléphone. Une vidéo enregistrée à l'avance ne connaît ni l'ordre des côtés ni le moment
des consignes.

| Mesure (`python scripts/calibrer_vivacite.py`) | Résultat |
|---|---|
| Photo bougée dans tous les sens (inclinaison, rotation, distance, JPEG) : images où elle semblerait avoir tourné la tête | **aucune** sur 2 visages × ~145 images, même dès un écart de 0,20 (seuil : 0,30) |
| Ancien critère, 6 visages × 3 000 fenêtres de 20 images | étendue jamais ≥ 0,40 pour une photo ; vraie tête qui tourne : 0,5 à 0,85 |

Le défi n'est demandé qu'aux visages reconnus (un inconnu ne peut pas être pointé). Le
statut est acquis tant que la même personne est suivie sans interruption ; il est perdu si
l'identité change sur la piste (un inconnu qui présente la photo de quelqu'un), si le
visage sort de l'image, ou sur veto du modèle.

**À l'enrôlement par caméra**, les poses « Gauche » et « Droite » ne sont photographiées que
si la tête a vraiment tourné (décalage ≥ 0,30 par rapport à la photo de face, dans des
sens opposés), et le serveur refuse un enrôlement dont les photos caméra ont une étendue
< 0,50 (photo plate : 0,41 au plus mesuré ; vraie tête : 0,77 à 1,22). Les photos
importées en sont exemptées : ce sont des fichiers fournis par l'administrateur connecté.

**2. Le modèle de vivacité d'InsightFace (veto).** `liveness.onnx` (InsightFace ≥ 2.2)
estime la probabilité qu'un visage soit réel. Il déclare une fraude si la médiane de ses
7 dernières images est < 0,50 (photo imprimée grossière, par exemple). Il n'est pas le
juge principal : sur une image webcam (visage ~100 px, JPEG), il a donné 0,91 à une photo
sur téléphone contre 0,95 à un vrai visage — inséparables par un seuil.

Protocole de test avec de vraies fraudes : [`docs/protocole_tests.md`](docs/protocole_tests.md), §4 et §5.

## Plateforme web

### Pages et rôles

| Page | Rôle | Accès |
|---|---|---|
| `/` | tableau de bord : pointages, présents et absents du jour, alertes anti-fraude | admin, lecteur |
| `/scanner` | reconnaissance en direct (webcam du navigateur) et pointage | admin, lecteur |
| `/people` | personnes connues : recherche ; renommage et retrait pour l'admin | admin, lecteur |
| `/register` | enrôlement : 8 à 10 photos, poses guidées à la caméra et/ou import | admin |
| `/login` | connexion | — |

Deux rôles, chacun avec son mot de passe dans `web/.env` :

| Rôle | Variable | Peut |
|---|---|---|
| **admin** | `FACEGUARD_ADMIN_PASSWORD` | tout : enrôler, renommer, retirer, consulter, scanner |
| **lecteur** | `FACEGUARD_VIEWER_PASSWORD` (facultatif) | consulter et scanner : le poste de pointage |

Un mot de passe doit faire **au moins 12 caractères**. Sans mot de passe admin valable
(absent ou trop court), un mot de passe temporaire est généré et affiché dans la console à
chaque démarrage ; un mot de passe lecteur trop court désactive le compte lecteur. Le rôle est vérifié par le serveur (403 sinon) ; l'interface masque en
plus ce que le lecteur ne peut pas faire.

Après **5 mots de passe refusés en 5 minutes**, une adresse IP est bloquée (réponse 429)
jusqu'à la fin de cette fenêtre. Les échecs sont inscrits au journal d'audit, et les
tentatives refusées pendant le blocage aussi (une ligne par minute au plus).

```
FACEGUARD_ADMIN_PASSWORD=un-mot-de-passe-long     # 12 caractères minimum
FACEGUARD_VIEWER_PASSWORD=un-autre-mot-de-passe    # facultatif : compte lecteur
FACEGUARD_SECRET_KEY=une-longue-chaine-aleatoire   # clé de signature du cookie de session
FACEGUARD_SECURE_COOKIES=1                         # uniquement derrière HTTPS (+ en-tête HSTS)
FACEGUARD_MAX_SCANNERS=4                           # scanners ouverts en même temps (défaut 4)
FACEGUARD_API_DOCS=1                               # développement : sert /docs et /openapi.json
```

**Sécurité** :

- **session** : cookie signé (HttpOnly, SameSite=Strict, 12 h) *et* enregistré côté
  serveur. La déconnexion le révoque aussitôt (un cookie copié ne sert plus à rien, un
  scanner ouvert est coupé) ; un redémarrage du serveur ferme toutes les sessions ;
- **requêtes** : celles qui modifient des données doivent venir du site lui-même
  (protection CSRF par l'en-tête `Origin`) ; 5 mots de passe faux en 5 minutes bloquent
  temporairement l'adresse IP ;
- **scanner** : le WebSocket vérifie la session et l'origine, au plus
  `FACEGUARD_MAX_SCANNERS` scanners ouverts, 20 images par seconde chacun, 3 Mo par
  message (`--ws-max-size`) ;
- **navigateur** (`web/headers.py`) : Content-Security-Policy (seuls les scripts du site
  s'exécutent, connexions limitées au site), interdiction d'afficher la plateforme dans un
  cadre d'un autre site (*clickjacking*), caméra réservée au site, API jamais gardée en
  cache ;
- **documentation de l'API** (`/docs`, `/openapi.json`) : désactivée sauf
  `FACEGUARD_API_DOCS=1`.

### Pointages

Une personne reconnue et validée n'est pointée qu'une fois par fenêtre de 30 minutes
(`FACE_ATTENDANCE_WINDOW_MINUTES`), même après un redémarrage du serveur. Chaque fraude
détectée crée une alerte, une seule par visage suivi. Les statistiques du tableau de bord
portent sur toute la journée, dans le fuseau `FACE_TIMEZONE` (par défaut celui du serveur).

### Enrôlement

Il faut entre **8 et 10 photos** par personne, obtenues de deux façons combinables :

- **caméra** : 8 poses guidées (face, gauche, droite, menton haut, menton bas, sourire,
  tête penchée, plus proche), plus 2 facultatives. Chaque photo n'est prise que si le visage
  est seul, assez grand, net, éclairé — et, pour les poses gauche et droite, vraiment tourné ;
- **import** : photos choisies dans ses fichiers (JPEG, PNG ou WebP). Elles sont réduites
  dans le navigateur puis vérifiées une par une ; une photo sans visage, floue, trop sombre
  ou avec plusieurs visages de taille comparable est refusée avec la raison.

Le serveur vérifie ensuite que les photos montrent toutes la même personne (au moins 6
exploitables) et que ce visage n'est pas déjà enregistré sous un autre nom. Saisir le nom
d'une personne existante complète son profil.

Le nom (50 caractères au plus) peut contenir des lettres, chiffres, espaces, tirets,
apostrophes et points ; il sert aussi de nom de dossier (`dataset/<nom>/`). Les espaces en
trop et un point final sont retirés (« Alice K. » devient « Alice K ») : Windows et les
disques NTFS refusent un dossier qui finit par un point.

### API

Tout `/api/*` exige une session, sauf `/api/session`. Le code de l'interface décrit ce
contrat dans [`frontend/src/api/types.ts`](frontend/src/api/types.ts).

| Méthode | Route | Rôle | Effet |
|---|---|---|---|
| GET / POST / DELETE | `/api/session` | — | état (avec le rôle) / connexion `{password}` / déconnexion |
| GET | `/api/config` | connecté | paramètres de l'enrôlement |
| GET | `/api/people` | connecté | personnes connues et dernier passage |
| GET | `/api/people/{id}/photo` | connecté | miniature du visage |
| POST | `/api/people/{id}/rename` | admin | renomme `{name}` |
| DELETE | `/api/people/{id}` | admin | retire la personne : photos et embeddings effacés définitivement |
| POST | `/api/check-face` | admin | contrôle qualité d'une image |
| POST | `/api/enrollments` | admin | enrôlement (8 à 10 photos) |
| GET | `/api/logs` | connecté | pointages et statistiques du jour |
| GET | `/api/audit` | admin | journal des actions (connexions et tentatives refusées, enrôlements, renommages, retraits) |
| WS | `/ws/detect` | connecté | flux de reconnaissance du scanner |
| GET | `/health` | public | état du serveur (détails si connecté) |

### Développer l'interface

Laisser uvicorn tourner, puis `cd frontend && npm run dev` et ouvrir
http://localhost:5173 : rechargement instantané, l'API et le WebSocket sont relayés vers
le port 8001.

## Scripts en ligne de commande

```bash
pip install -r requirements.txt     # dépendances des scripts (OpenCV avec fenêtres, matplotlib)

# 1. Photographier une personne (qui a donné son accord) : 20 photos, une seule personne dans le champ
python src/01_capture_dataset.py --name marie --count 20

# 2. Construire la base de visages à partir de dataset/ -> models/faceguard.sqlite3 (copie .bak avant)
python src/02_encode_faces.py

# 3. Reconnaissance temps réel (q = quitter, s = capture, l = vivacité on/off)
python src/03_recognize_webcam.py
python src/03_recognize_webcam.py --det-size 320 --no-liveness   # PC lent / démo sans vivacité

# 4. Évaluation complète -> docs/evaluation_report.md
python src/04_evaluate.py
```

Tests par condition (face, tête tournée, éclairage, plusieurs personnes, inconnus,
fraudes) : suivre [`docs/protocole_tests.md`](docs/protocole_tests.md), puis relancer
`04_evaluate.py` et `scripts/calibrer_vivacite.py`.

Autres scripts : `scripts/diagnostic_supabase.py` (vérifie la configuration Supabase),
`scripts/migrer_base_locale.py` (import manuel d'une ancienne base `.npz`) et
`scripts/generer_rapport.py` (régénère le rapport PDF à partir de sa source
`docs/rapport/rapport.html` ; nécessite `pip install playwright` puis
`python -m playwright install chromium-headless-shell`).

## Données et confidentialité

| Donnée | Où | Pourquoi |
|---|---|---|
| Personnes (identifiant + nom) | base locale **et** Supabase | le nom peut changer sans perdre l'historique |
| Embeddings de visage, miniatures | base locale uniquement (`models/faceguard.sqlite3`) | données biométriques (RGPD art. 9) : **jamais envoyées dans le cloud** |
| Photos d'enrôlement | `dataset/<nom>/` | ré-encodage complet possible |
| Pointages et alertes | base locale, puis Supabase | une coupure réseau ne perd rien : les pointages en attente sont renvoyés toutes les 30 s |
| Journal d'audit | base locale uniquement | qui (rôle, adresse IP) a enrôlé, renommé, retiré qui, et les connexions, tentatives refusées comprises (une ligne par minute pendant un blocage) ; page **Journal** (administrateur) |

Ces données ne sont jamais versionnées (`.gitignore`) ni copiées dans l'image Docker. Le
consentement de chaque personne est demandé à l'enrôlement.

**Droit à l'effacement** : l'administrateur peut retirer une personne à tout moment (page
**Personnes**). Ses embeddings, sa miniature et ses photos sont **effacés définitivement**
(la base locale utilise `secure_delete` : les octets supprimés ne restent pas dans le
fichier). Ses pointages restent visibles, sans lien vers elle, jusqu'à la fin de leur durée
de conservation. Attention : la copie `models/faceguard.sqlite3.bak` créée par
`src/02_encode_faces.py` garde l'état d'avant le ré-encodage (lisible par le seul compte du serveur,
comme la base), à supprimer si besoin.

**Durée de conservation** : les pointages sont effacés après **90 jours**, en local et dans
Supabase, et le journal d'audit après 365 jours (au démarrage du serveur puis chaque jour).

```
FACE_ATTENDANCE_RETENTION_DAYS=90     # 0 = conserver sans limite
FACE_AUDIT_RETENTION_DAYS=365
```

### Protéger les données sur la machine

Embeddings, photos et `web/.env` (clé Supabase `service_role`, mots de passe) ne doivent
être lisibles que par le compte qui fait tourner le serveur. Le serveur rend la base locale
privée (droits `600`) et crée les dossiers de photos en `700`, mais **un disque NTFS ou FAT
monté pour tous les comptes ignore ces droits** : tout y est lisible par tous. Le serveur
le signale au démarrage (`[SÉCURITÉ] Lisible(s) par tous...`).

**Les droits de fichiers ne protègent pas non plus d'un programme lancé sous le même compte** :
un dossier monté dans des conteneurs Docker (gestionnaire de fichiers, lecteur multimédia…)
qui tournent avec votre identifiant (`PUID=1000`) leur est entièrement lisible. Gardez le
dépôt et ses données dans un dossier qu'aucun conteneur ne monte
(`docker inspect -f '{{range .Mounts}}{{.Source}} {{end}}' <conteneur>` liste ce qu'il voit).

Pour un disque NTFS ou FAT, ranger les données sur une partition Linux (ext4), dans un dossier privé :

```bash
mkdir -p ~/.local/share/faceguard && chmod 700 ~/.local/share/faceguard
mv models/faceguard.sqlite3 dataset ~/.local/share/faceguard/
mv web/.env ~/.local/share/faceguard/faceguard.env && chmod 600 ~/.local/share/faceguard/faceguard.env
```

puis, avant de lancer le serveur ou les scripts (par exemple dans `~/.bashrc`) :

```bash
export FACEGUARD_ENV_FILE=~/.local/share/faceguard/faceguard.env
export FACE_LOCAL_DB_PATH=~/.local/share/faceguard/faceguard.sqlite3
export FACE_DATASET_DIR=~/.local/share/faceguard/dataset
```

**Ancienne base** : sur une base locale neuve, l'ancien fichier `models/encodings_arcface.npz`
et le journal `docs/recognition_log.csv` sont importés automatiquement, une seule fois
(une base vidée volontairement n'est pas réimportée). Les fichiers d'origine ne sont pas modifiés.

### Supabase (optionnel)

Sans Supabase, tout reste dans la base locale et le tableau de bord en affiche la raison.
Pour l'activer :

1. Dans Supabase, *SQL Editor*, exécuter [`docs/supabase_setup.sql`](docs/supabase_setup.sql) :
   crée les tables `persons` et `attendance_logs` et active la **Row Level Security**
   (relançable sans risque sur une base créée par une version précédente).
2. Ajouter dans `web/.env` la clé **service_role** (secrète, jamais dans le navigateur ni sur GitHub) :

   ```
   SUPABASE_URL=https://votre-projet.supabase.co
   SUPABASE_KEY=votre-cle-service-role
   ```
3. Vérifier avec le même Python que le serveur : `python scripts/diagnostic_supabase.py`.

## Réglages

Tous les paramètres sont dans [`core/config.py`](core/config.py) (avec la justification de
chaque valeur) et peuvent être changés par variable d'environnement :

| Domaine | Variables |
|---|---|
| Reconnaissance | `FACE_THRESHOLD` (0.45), `FACE_KNN_K` (3), `FACE_DET_SIZE` (640 ; 320 ≈ 1,7 fois plus rapide, mesuré), `FACE_USE_GPU=1` |
| Suivi | `FACE_SMOOTHING` (15 images) |
| Vivacité | `FACE_LIVENESS=0` (désactive), `FACE_LIVENESS_CHALLENGE_STEPS` (3), `FACE_LIVENESS_CHALLENGE_TURN` (0.30), `FACE_LIVENESS_CHALLENGE_TIMEOUT` (4 s), `FACE_LIVENESS_CHALLENGE_MAX_FAILURES` (2), `FACE_LIVENESS_LOCKOUT_FAILURES` (3), `FACE_LIVENESS_LOCKOUT_MINUTES` (10), `FACE_LIVENESS_MODEL=0` (sans veto), `FACE_LIVENESS_SPOOF` (0.50), `FACE_LIVENESS_WINDOW` (7) |
| Enrôlement | `FACE_ENROLL_PARALLAX` (0.50), `FACE_ENROLL_TURN` (0.30) |
| Pointages | `FACE_ATTENDANCE_WINDOW_MINUTES` (30), `FACE_TIMEZONE` (ex. `Africa/Abidjan`) |
| Chemins | `FACE_LOCAL_DB_PATH`, `FACE_DATASET_DIR`, `FACE_MODELS_DIR`, `FACE_DOCS_DIR`, `FACE_SPA_DIR` |

## Docker

```bash
docker build -t faceguard -f web/Dockerfile .
docker run -p 8001:8001 --env-file web/.env \
  -v "$PWD/models:/app/models" -v "$PWD/dataset:/app/dataset" -v "$PWD/docs:/app/docs" faceguard
```

L'image compile l'interface (étape Node), embarque les modèles InsightFace et le modèle de
vivacité, et tourne sous un utilisateur sans privilèges. Elle ne contient **aucune donnée
biométrique** : `models/` et `dataset/` sont montés en volume.

## Tests et qualité

```bash
pip install -r requirements-dev.txt   # sans insightface : les tests utilisent un faux détecteur
ruff check .
pytest                                 # moteur, stockage, vivacité, pointages, API, rôles, services
cd frontend && npm run typecheck && npm test   # TypeScript strict + Vitest
```

La CI GitHub ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) lance tout cela, plus
la compilation de l'interface et la construction de l'image Docker, sur les pull requests,
à chaque push sur `main` et chaque lundi pour l'audit.

Le [guide du workflow GitHub](docs/workflow_github.md) présente les conditions de fusion
et les huit scénarios vérifiés. Les sept premiers portent sur les protections et le nettoyage
des branches de FaceGuard. Le [test Dependabot](docs/workflow_github.md#test-dependabot)
vérifie la création automatique d’une PR de sécurité dans un dépôt isolé.

### Dépendances et failles connues

- **Versions figées** : `web/requirements-lock.txt` donne la version exacte de chacune des
  dépendances de la plateforme web (directes et indirectes) ; l'image Docker l'utilise.
  Après une modification de `web/requirements.txt` : `python scripts/verrouiller_dependances.py`.
  Les scripts (`requirements.txt`), les tests (`requirements-dev.txt`) et l'interface
  (`frontend/package-lock.json`) sont figés eux aussi.
- **Audit** : la CI échoue si une faille connue touche une dépendance (`pip-audit` sur
  l'environnement des tests et sur `web/requirements-lock.txt`, `npm audit` sur l'interface,
  outils de développement compris). Exception documentée dans la CI : CVE-2026-137940
  (pillow, fonction `ImageMath` jamais utilisée par FaceGuard, sans correctif publié).
- **Mises à jour** : Dependabot ([`.github/dependabot.yml`](.github/dependabot.yml)) propose
  chaque semaine une PR par écosystème (Python, interface, actions GitHub) ; rien n'est
  fusionné sans passer la CI. Côté plateforme web, il met à jour les versions exactes de
  `web/requirements-lock.txt` (ce qu'installe l'image), sans toucher aux versions minimales
  de `web/requirements.txt`. httpx reste en 0.28 et websockets en 15 : les paquets de supabase refusent les versions suivantes.

## Organisation du code

```
core/                   cœur IA partagé par les scripts et le web
  config.py             chemins et paramètres (justifiés)
  engine.py             InsightFace + FAISS : détection, embedding, identification par personne
  tracking.py           suivi des visages, vote temporel, vivacité (défi aléatoire + veto du modèle)
  store.py              base locale SQLite : personnes, embeddings, miniatures, pointages
  attendance.py         règles de pointage (fenêtre, alertes, statistiques du jour)
  migration.py          import unique de l'ancienne base .npz et du journal CSV
  drawing.py            affichage OpenCV (nom au-dessus du visage)
src/                    scripts : 01 capture · 02 encodage · 03 webcam · 04 évaluation
scripts/                calibration de la vivacité, diagnostic Supabase, migration manuelle
web/                    API FastAPI ; sert web/spa/ (interface compilée)
  app.py                assemblage : démarrage, middlewares, routeurs, erreurs métier -> HTTP
  auth.py               session, rôles admin / lecteur, CSRF, limitation des essais
  headers.py            en-têtes de sécurité HTTP (CSP, anti-clickjacking, cache)
  routers/              routes par domaine : session, people, enrollment, attendance, system
  services/             règles métier sans FastAPI : enrôlement, personnes, tableau de bord,
                        durée de conservation, journal d'audit
  engine/stream.py      WebSocket du scanner
  database/             synchronisation Supabase (avec file d'attente locale)
frontend/               interface React + TypeScript (Vite)
  src/pages/            tableau de bord, scanner, enrôlement, personnes, journal d'audit, connexion
  src/components/       mise en page, avatar, icônes, notifications
  src/hooks/            caméra, session et rôle, état du serveur
  src/lib/              dessin des visages, règle « tournez la tête », formatage
  src/api/              client typé de l'API et description de son contrat
tests/                  tests pytest
docs/                   rapport, évaluation, protocole de tests, schéma Supabase
dataset/<personne>/     photos d'enrôlement (non versionnées : données personnelles)
dataset_test_externe/   photos prises un autre jour, pour l'évaluation
models/                 base locale faceguard.sqlite3 (non versionnée : données biométriques)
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

- **Anti-fraude** : le défi a été calibré sur des photos déformées par calcul (2 visages
  seulement) ; un taux sur un grand jeu de vraies fraudes reste à mesurer
  (`docs/protocole_tests.md`, §5). Le défi arrête une **vidéo enregistrée** ; il n'arrête
  pas quelqu'un qui pilote **en direct** une vidéo ou un hypertrucage (deepfake) temps
  réel, ni un masque 3D porté par une personne qui suit les consignes (le veto du modèle
  peut en attraper une partie). À l'enrôlement, l'épreuve ne
  s'applique pas aux photos importées : l'administrateur est supposé de confiance.
- **Petit dataset** (5 personnes, une ou deux séances) : les chiffres sont encourageants mais
  pas statistiquement solides. Il faudrait plus de personnes et d'autres conditions
  (éclairage, lunettes, masque, âge).
- Visages très tournés, flous ou trop petits (< ~40 px) : non détectés ou mal reconnus.
- **Performances** : sur CPU, l'analyse d'une image prend 100 à 250 ms selon la machine et
  `FACE_DET_SIZE` (3 à 5 images par seconde sur le scanner).
- **Biais** possibles des modèles pré-entraînés selon les populations peu représentées
  dans leurs données d'entraînement.
- **Licence des modèles** : les modèles InsightFace (`buffalo_l`, `liveness.onnx`) sont
  distribués pour un usage **non commercial** (recherche, enseignement). Un déploiement
  commercial exigerait une licence InsightFace ou d'autres modèles.
- **Données biométriques** : consentement obligatoire, photos et embeddings à ne pas publier,
  droit de retrait via la page **Personnes**.

## Licence

Copyright © 2026 donsfak. Tous droits réservés.

La [licence propriétaire de FaceGuard](LICENSE) autorise la consultation et
la copie locale pour étude personnelle. Pour exécuter, modifier ou redistribuer
le logiciel, demandez au préalable l’autorisation écrite de
[donsfak](https://github.com/donsfak). Les modèles et dépendances tiers
conservent leurs propres conditions.

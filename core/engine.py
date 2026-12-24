"""
Moteur de reconnaissance faciale partagé (scripts CLI + plateforme web).

Pipeline pour chaque image :
    image BGR
      -> SCRFD      : détection des visages + 5 points clés (yeux, nez, bouche)
      -> alignement : le visage est redressé à partir des 5 points (112x112)
      -> ArcFace    : embedding de 512 dimensions, normalisé (norme L2 = 1)
      -> FAISS      : recherche des k plus proches voisins par produit scalaire
                      (= similarité cosinus, puisque les vecteurs sont normalisés)
      -> vote k-NN + seuil : identité ou "Inconnu"

La base de référence (les "embeddings connus") est stockée dans une base
SQLite locale (core/store.py) : chaque personne a un identifiant stable, et
l'identification renvoie cet identifiant en plus du nom affiché.
"""

from __future__ import annotations

import re
import threading
import unicodedata
import warnings
from collections import Counter
from pathlib import Path
from typing import NamedTuple

import cv2
import faiss
import numpy as np

from core import config
from core.store import EMBEDDING_DIM, LocalStore, Person

# InsightFace 2.2 appelle une fonction de scikit-image dépréciée à chaque visage
# aligné : l'avertissement (sans effet sur les résultats) noyait les logs du serveur.
warnings.filterwarnings("ignore", message=r".*`estimate` is deprecated.*", category=FutureWarning)

# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------

_NAME_ALLOWED = re.compile(r"^[\w\- '.]+$", re.UNICODE)


def normalize_name(raw_name: str) -> str:
    """Nettoie un nom saisi par l'utilisateur et vérifie qu'il est utilisable
    comme nom de dossier (pas de '/', pas de '..', longueur raisonnable).

    Lève ValueError avec un message lisible si le nom est invalide.
    """
    name = unicodedata.normalize("NFC", (raw_name or "")).strip()
    name = re.sub(r"\s+", " ", name)
    # Point final retiré (« Alice K. » -> « Alice K ») : Windows et les disques NTFS
    # refusent un dossier qui finit par un point, et dataset/<nom>/ ne pourrait être
    # ni créé ni renommé (la base, elle, aurait déjà changé).
    name = name.rstrip(". ")
    if not name:
        raise ValueError("Le nom est vide.")
    if len(name) > 50:
        raise ValueError("Le nom ne doit pas dépasser 50 caractères.")
    if not _NAME_ALLOWED.match(name) or name.startswith(".") or ".." in name:
        raise ValueError("Le nom ne peut contenir que des lettres, chiffres, espaces, tirets, apostrophes et points.")
    if name.lower() in (config.UNKNOWN_LABEL.lower(), config.SPOOF_LABEL.lower()):
        raise ValueError("Ce nom est réservé par le système.")
    return name


def largest_face(faces):
    """Visage à la plus grande boîte englobante (évite d'encoder quelqu'un en arrière-plan)."""
    if not faces:
        return None
    return max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))


def choose_consistent_faces(faces_per_image, min_sim: float = 0.30):
    """Pour une MÊME personne, choisit dans chaque image le visage qui lui correspond.

    Problème réel rencontré dans le dataset : sur certaines photos, une autre
    personne apparaît en arrière-plan et son visage est parfois le plus grand
    (ex. oyetola_000.jpg). "Garder le plus grand visage" encodait alors la
    mauvaise personne sous le mauvais nom -> faux positifs.

    Méthode :
      1. on prend le plus grand visage de chaque image (la personne photographiée,
         dans la grande majorité des cas) ;
      2. le "médoïde" = celui qui ressemble le plus aux autres : c'est notre
         référence. Un intrus présent sur quelques photos seulement ne peut pas
         l'être (ex. dataset kadi : une personne en arrière-plan sur toutes les
         photos, mais toujours plus petite que la personne photographiée) ;
      3. centroïde = moyenne des plus grands visages proches du médoïde ;
      4. pour chaque image, on garde le visage le plus proche du centroïde,
         ou rien si sa similarité est < min_sim (image aberrante, signalée).

    Retourne (embeddings, similarités_au_centroïde) — None pour une image rejetée.
    """
    embs = [[f.normed_embedding.astype(np.float32) for f in faces] for faces in faces_per_image]
    largest = [largest_face(f).normed_embedding.astype(np.float32) for f in faces_per_image if f]
    if not largest:
        return [None] * len(embs), [0.0] * len(embs)

    ref = np.stack(largest)
    if len(ref) > 1:
        pair = ref @ ref.T
        np.fill_diagonal(pair, np.nan)
        medoid = ref[int(np.nanargmax(np.nanmedian(pair, axis=1)))]
    else:
        medoid = ref[0]
    inliers = ref[ref @ medoid >= min_sim]
    centroid = inliers.mean(axis=0) if len(inliers) else medoid
    centroid = centroid / np.linalg.norm(centroid)

    chosen, sims = [], []
    for candidates in embs:
        if not candidates:
            chosen.append(None)
            sims.append(0.0)
            continue
        scores = [float(c @ centroid) for c in candidates]
        best = int(np.argmax(scores))
        ok = scores[best] >= min_sim
        chosen.append(candidates[best] if ok else None)
        sims.append(scores[best])

    # 4. Garde-fou par paires : chaque visage retenu doit ressembler à la
    #    MAJORITÉ des autres (médiane). Un centroïde seul ne suffit pas : avec
    #    3 personnes différentes, chacune est à ~0.55 de leur moyenne.
    kept = [i for i, c in enumerate(chosen) if c is not None]
    if len(kept) >= 2:
        mat = np.stack([chosen[i] for i in kept])
        pair = mat @ mat.T
        np.fill_diagonal(pair, np.nan)
        medians = np.nanmedian(pair, axis=1)
        for i, med in zip(kept, medians):
            if med < min_sim:
                chosen[i] = None
                sims[i] = float(med)
    return chosen, sims


def list_dataset_images(dataset_dir: Path):
    """Retourne [(nom_personne, chemin_image), ...] pour un dossier dataset/<personne>/*.jpg."""
    dataset_dir = Path(dataset_dir)
    items = []
    if not dataset_dir.is_dir():
        return items
    for person_dir in sorted(p for p in dataset_dir.iterdir() if p.is_dir()):
        for img in sorted(person_dir.iterdir()):
            if img.suffix.lower() in config.IMAGE_EXTENSIONS:
                items.append((person_dir.name, img))
    return items


# ---------------------------------------------------------------------------
# Moteur
# ---------------------------------------------------------------------------

class Match(NamedTuple):
    """Résultat d'une identification. person_id est None pour « Inconnu »."""
    person_id: str | None
    name: str
    similarity: float


class FaceEngine:
    """Détection + embedding (InsightFace) et identification (FAISS + vote k-NN).

    La galerie (les embeddings connus) vit en mémoire pour la recherche FAISS ;
    sa source de vérité est le stockage local `store` (core/store.py). Sans
    `store`, la galerie est purement en mémoire (évaluation, capture du dataset).
    """

    def __init__(
        self,
        store: LocalStore | None = None,
        threshold: float = config.THRESHOLD,
        knn_k: int = config.KNN_K,
        det_size: int = config.DET_SIZE,
        gpu: bool = config.USE_GPU,
        model_name: str = config.MODEL_NAME,
        face_app=None,
        liveness_model=None,
    ):
        """`face_app` : détecteur déjà construit (objet avec une méthode get(image)).
        Sert aux tests, qui n'ont pas besoin de charger les ~300 Mo de modèles.
        `liveness_model` : objet avec predict(image, kps) -> {status, live_score} ;
        par défaut le modèle de vivacité d'InsightFace s'il est disponible."""
        self.store = store
        self.threshold = threshold
        self.knn_k = knn_k

        if face_app is None:
            # Import ici et non en tête de fichier : les tests et la CI n'ont pas
            # besoin d'installer insightface (compilation C++).
            from insightface.app import FaceAnalysis

            print(f"[IA] Chargement d'InsightFace '{model_name}' (det_size={det_size}, gpu={gpu})...")
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if gpu else ["CPUExecutionProvider"]
            # buffalo_l contient 5 réseaux (détection, reconnaissance, âge/genre,
            # landmarks 2D-106 et 3D-68). On ne charge QUE les deux utiles :
            # les 3 autres étaient exécutés pour chaque visage sans jamais être lus
            # -> gain de vitesse important sur CPU.
            face_app = FaceAnalysis(name=model_name, allowed_modules=["detection", "recognition"], providers=providers)
            face_app.prepare(ctx_id=0 if gpu else -1, det_size=(det_size, det_size))
            if liveness_model is None and config.LIVENESS_ENABLED and config.LIVENESS_MODEL:
                liveness_model = load_liveness_model(gpu)
        self.app = face_app
        self.liveness = liveness_model

        self._infer_lock = threading.Lock()   # sérialise l'inférence ONNX
        self._db_lock = threading.RLock()     # protège index FAISS + étiquettes

        self.encodings = np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        self.names: list[str] = []            # nom affiché, par vecteur
        self.person_ids: list[str] = []       # identifiant de personne, par vecteur
        self.index = None
        if self.store is not None:
            self.reload()

    # --------------------------------------------------------------- galerie
    def _require_store(self) -> LocalStore:
        if self.store is None:
            raise RuntimeError("Aucun stockage configuré (FaceEngine(store=...))")
        return self.store

    def reload(self):
        """(Re)charge la galerie depuis le stockage et reconstruit l'index FAISS."""
        vectors, person_ids, names = self._require_store().load_gallery()
        self.set_gallery(vectors, names, person_ids)
        print(f"[IA] Base chargée : {len(names)} embeddings, {len(set(person_ids))} personnes.")

    def set_gallery(self, encodings: np.ndarray, names: list[str], person_ids: list[str] | None = None):
        """Remplace la galerie en mémoire. Utilisé directement par l'évaluation, qui
        n'a pas d'identifiants : le nom sert alors d'identifiant."""
        encodings = np.ascontiguousarray(encodings, dtype=np.float32).reshape(-1, EMBEDDING_DIM)
        person_ids = list(names) if person_ids is None else list(person_ids)
        if not len(encodings) == len(names) == len(person_ids):
            raise ValueError("encodings, names et person_ids n'ont pas la même longueur")
        with self._db_lock:
            self.encodings = encodings
            self.names = list(names)
            self.person_ids = person_ids
            if len(names) == 0:
                self.index = None
            else:
                index = faiss.IndexFlatIP(encodings.shape[1])
                index.add(encodings)
                self.index = index

    def people(self) -> dict[str, int]:
        """{nom: nombre d'embeddings} pour chaque personne de la galerie en mémoire."""
        with self._db_lock:
            return dict(sorted(Counter(self.names).items(), key=lambda kv: kv[0].lower()))

    def canonical_name(self, name: str) -> str:
        """Réutilise l'orthographe existante si le nom est déjà connu à la casse près
        (évite d'avoir 'falibeta' et 'Falibeta' comme deux personnes différentes)."""
        person = self.store.find_by_name(name) if self.store is not None else None
        return person.display_name if person else name

    def add_person(self, name: str, embeddings: list[np.ndarray], source: str = "web") -> Person:
        """Ajoute les embeddings d'une personne (tous, pas seulement la moyenne :
        le vote k-NN a besoin de plusieurs vecteurs par personne). La personne est
        créée si son nom (à la casse près) n'existe pas encore."""
        name = normalize_name(name)
        new = np.asarray(embeddings, dtype=np.float32).reshape(-1, EMBEDDING_DIM)
        new /= np.linalg.norm(new, axis=1, keepdims=True)
        person = self._require_store().add_embeddings(name, new, source)
        self.reload()
        return person

    def rename_person(self, person_id: str, new_name: str) -> Person:
        """Renomme une personne : ses embeddings et ses pointages la suivent (même identifiant)."""
        person = self._require_store().rename_person(person_id, normalize_name(new_name))
        self.reload()
        return person

    def remove_person(self, person_id: str) -> int:
        removed = self._require_store().delete_person(person_id)
        if removed:
            self.reload()
        return removed

    def similarity_to_person(self, embedding: np.ndarray, person_id: str) -> float:
        """Similarité cosinus entre un embedding et le profil moyen d'une personne
        (0.0 si la personne n'existe pas). Sert à vérifier qu'une photo ajoutée
        à un profil existant montre bien la même personne."""
        with self._db_lock:
            idx = [i for i, p in enumerate(self.person_ids) if p == person_id]
            if not idx:
                return 0.0
            centroid = self.encodings[idx].mean(axis=0)
        centroid /= np.linalg.norm(centroid)
        query = np.asarray(embedding, dtype=np.float32).reshape(-1)
        return float(query @ centroid / np.linalg.norm(query))

    def person_centroid(self, person_id: str) -> np.ndarray | None:
        with self._db_lock:
            idx = [i for i, p in enumerate(self.person_ids) if p == person_id]
            if not idx:
                return None
            centroid = self.encodings[idx].mean(axis=0)
        return centroid / np.linalg.norm(centroid)

    # ------------------------------------------------------------- inférence
    def detect(self, frame_bgr: np.ndarray):
        """Détection + embedding de tous les visages d'une image (objets insightface Face)."""
        with self._infer_lock:
            return self.app.get(frame_bgr)

    def match(self, embedding: np.ndarray) -> Match:
        """Vote k-NN parmi les voisins dont la similarité dépasse le seuil.

        Le vote porte sur l'identifiant de personne. Si aucun voisin ne dépasse le
        seuil, retourne « Inconnu » avec la meilleure similarité trouvée : ce score
        reste utile pour comprendre pourquoi la personne a été rejetée.
        """
        with self._db_lock:
            if self.index is None or self.index.ntotal == 0:
                return Match(None, config.UNKNOWN_LABEL, 0.0)
            k = min(self.knn_k, self.index.ntotal)
            query = np.asarray(embedding, dtype=np.float32).reshape(1, -1)
            sims, idxs = self.index.search(query, k)
            neighbours = [(self.person_ids[int(i)], self.names[int(i)], float(s))
                          for s, i in zip(sims[0], idxs[0]) if i != -1]

        if not neighbours:
            return Match(None, config.UNKNOWN_LABEL, 0.0)
        candidates = [(pid, s) for pid, _, s in neighbours if s >= self.threshold]
        if not candidates:
            return Match(None, config.UNKNOWN_LABEL, neighbours[0][2])

        votes = Counter(pid for pid, _ in candidates)
        best_sim: dict[str, float] = {}
        for pid, s in candidates:
            best_sim[pid] = max(best_sim.get(pid, -1.0), s)
        # Majorité des votes ; en cas d'égalité, la meilleure similarité l'emporte.
        winner = max(votes, key=lambda pid: (votes[pid], best_sim[pid]))
        name = next(n for pid, n, _ in neighbours if pid == winner)
        return Match(winner, name, best_sim[winner])

    def identify(self, embedding: np.ndarray) -> tuple[str, float]:
        """Comme match(), sans l'identifiant : (nom ou « Inconnu », similarité)."""
        m = self.match(embedding)
        return m.name, m.similarity

    def live_score(self, frame_bgr: np.ndarray, face) -> float | None:
        """Probabilité que ce visage soit un vrai visage (et non une photo ou un écran).
        None si le modèle n'est pas chargé, ou si le visage est trop près du bord de
        l'image pour être évalué (le modèle a besoin d'une marge autour du visage)."""
        if self.liveness is None:
            return None
        with self._infer_lock:
            result = self.liveness.predict(frame_bgr, face.kps)
        return float(result["live_score"]) if result.get("status") == "ok" else None

    def analyze(self, frame_bgr: np.ndarray) -> list[dict]:
        """Détecte et identifie tous les visages. Types Python natifs -> sérialisable en JSON.
        `live_score` n'est présent que si le modèle de vivacité est chargé."""
        results = []
        for face in self.detect(frame_bgr):
            m = self.match(face.normed_embedding)
            x1, y1, x2, y2 = (int(v) for v in face.bbox)
            result = {
                "box": [x1, y1, x2, y2],
                "kps": face.kps.astype(float).tolist(),
                "identity": m.name,
                "person_id": m.person_id,
                "similarity": round(float(m.similarity), 4),
                "det_score": round(float(face.det_score), 4),
            }
            if self.liveness is not None:
                score = self.live_score(frame_bgr, face)
                result["live_score"] = None if score is None else round(score, 4)
            results.append(result)
        return results

    def embed_largest_face(self, image_bgr: np.ndarray):
        """Embedding du visage principal d'une photo, ou None si aucun visage."""
        face = largest_face(self.detect(image_bgr))
        return None if face is None else face.normed_embedding.astype(np.float32)


def load_liveness_model(gpu: bool = False):
    """Modèle de vivacité d'InsightFace (>= 2.2), téléchargé au premier lancement
    (1,5 Mo, empreinte SHA-256 vérifiée) dans ~/.insightface/addons/.
    Retourne None, avec un message, s'il n'est pas disponible : la vivacité repose
    alors sur le seul défi « tourner la tête » (le modèle n'est qu'un veto)."""
    try:
        from insightface.addons.catalog import ensure_addon
        from insightface.addons.liveness import Liveness
    except ImportError:
        print("[IA] Vivacité : InsightFace < 2.2 sans modèle de vivacité -> défi seul.")
        return None
    try:
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if gpu else ["CPUExecutionProvider"]
        model = Liveness(ensure_addon("liveness"), providers=providers)
    except Exception as exc:  # téléchargement impossible (hors ligne), fichier corrompu...
        print(f"[IA] Vivacité : modèle indisponible ({exc}) -> défi seul.")
        return None
    print("[IA] Vivacité : modèle InsightFace liveness.onnx chargé.")
    return model


def encode_dataset(engine: FaceEngine, dataset_dir: Path = config.DATASET_DIR, verbose: bool = True):
    """Encode toutes les images de dataset/<personne>/ -> (encodings, names, rapport).

    Le rapport liste les images ignorées (illisibles, sans visage, ou dont aucun
    visage ne ressemble au reste des photos de la personne) et celles qui
    contenaient plusieurs visages : c'est la partie "qualité du dataset".
    """
    by_person: dict[str, list] = {}
    for person, path in list_dataset_images(dataset_dir):
        by_person.setdefault(person, []).append(path)

    encodings, names = [], []
    skipped, multi_face = [], []
    for person, paths in by_person.items():
        faces_per_image, kept_paths = [], []
        for path in paths:
            image = cv2.imread(str(path))
            if image is None:
                skipped.append((str(path), "illisible"))
                continue
            faces = engine.detect(image)
            if not faces:
                skipped.append((str(path), "aucun visage détecté"))
                continue
            if len(faces) > 1:
                multi_face.append(str(path))
            faces_per_image.append(faces)
            kept_paths.append(path)

        chosen, sims = choose_consistent_faces(faces_per_image)
        for path, emb, sim in zip(kept_paths, chosen, sims):
            if emb is None:
                skipped.append((str(path), f"visage incohérent avec les autres photos (sim={sim:.2f})"))
                continue
            encodings.append(emb)
            names.append(person)

    if verbose:
        for path in multi_face:
            print(f"  [INFO] plusieurs visages : {path} (visage de la personne sélectionné)")
        for path, why in skipped:
            print(f"  [SKIP] {path} : {why}")
    report = {"processed": len(names), "skipped": len(skipped), "people": len(set(names)),
              "multi_face_images": len(multi_face), "skipped_details": skipped}
    arr = np.array(encodings, dtype=np.float32).reshape(-1, 512)
    return arr, names, report

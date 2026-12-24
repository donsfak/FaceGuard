"""Enrôlement : contrôle qualité d'une image, puis enregistrement d'une personne à
partir de 8 à 10 photos (captures guidées à la caméra et/ou photos importées)."""

from __future__ import annotations

import time
from dataclasses import dataclass

import cv2
import numpy as np

from core import config
from core.engine import FaceEngine, choose_consistent_faces, largest_face, normalize_name
from core.tracking import parallax_coords
from database.crud import Repository
from services.errors import Conflict, InvalidInput

# Quota d'un enrôlement : 8 à 10 photos. Quelques photos peuvent être écartées à
# l'analyse (visage absent, autre personne...) : il en faut au moins MIN_VALID_PHOTOS.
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


@dataclass(frozen=True)
class Upload:
    """Fichier reçu : nommé camera_<n>.jpg ou import_<n>.jpg par l'interface.
    `content` vaut None si le fichier dépasse MAX_UPLOAD_BYTES."""
    filename: str
    content: bytes | None


def enrollment_limits() -> dict:
    return {"min_photos": MIN_PHOTOS, "max_photos": MAX_PHOTOS, "enroll_turn": config.ENROLL_TURN,
            "duplicate_sim": DUPLICATE_SIM}


class EnrollmentService:
    def __init__(self, engine: FaceEngine, repo: Repository):
        self.engine, self.repo = engine, repo

    # ------------------------------------------------------------ contrôle qualité
    def check_face(self, content: bytes, mode: str) -> dict:
        """Contrôle qualité d'une image de la caméra avant capture (mode "camera") ou
        d'une photo importée (mode "import"). Statut + message pour l'utilisateur :
        none | multiple | too_small | too_dark | blurry | spoof | ok."""
        engine = self.engine
        frame = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise InvalidInput("Image illisible.")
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
                return reply("multiple", "Plusieurs visages de taille comparable : recadrez la photo sur la personne."
                             if imported else "Plusieurs visages détectés : une seule personne devant la caméra.",
                             largest_face(faces))
            background = len(faces) - 1
            face = faces[areas[-1][1]]
        else:
            face = faces[0]
        x1, y1, x2, y2 = (int(v) for v in face.bbox)
        if imported and (x2 - x1) < MIN_IMPORT_FACE_PX:
            return reply("too_small", f"Visage trop petit (moins de {MIN_IMPORT_FACE_PX} pixels) : "
                                      "utilisez une photo plus rapprochée.", face)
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

    # ------------------------------------------------------------------ enrôlement
    def enroll(self, raw_name: str, uploads: list[Upload], source: str = "camera") -> dict:
        """Si le nom existe déjà, les nouvelles photos complètent son profil, après
        vérification qu'elles montrent bien la même personne."""
        engine, store = self.engine, self.engine.store
        try:
            clean_name = engine.canonical_name(normalize_name(raw_name))
        except ValueError as exc:
            raise InvalidInput(str(exc)) from exc
        if not MIN_PHOTOS <= len(uploads) <= MAX_PHOTOS:
            raise InvalidInput(f"Envoyez entre {MIN_PHOTOS} et {MAX_PHOTOS} photos ({len(uploads)} reçue(s)).")

        rejected = []                        # [{file, reason}] : renvoyé à l'interface
        faces_per_image, images, filenames, sources = [], [], [], []
        for up in uploads:
            if up.content is None:
                rejected.append({"file": up.filename, "reason": "fichier de plus de 5 Mo"})
                continue
            frame = cv2.imdecode(np.frombuffer(up.content, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                rejected.append({"file": up.filename, "reason": "image illisible"})
                continue
            faces = [f for f in engine.detect(frame) if f.det_score >= 0.5]
            if not faces:
                rejected.append({"file": up.filename, "reason": "aucun visage détecté"})
                continue
            faces_per_image.append(faces)
            images.append(frame)
            filenames.append(up.filename)
            sources.append("import" if up.filename.startswith("import") or source == "import" else "web")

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
                raise InvalidInput({
                    "message": "Les photos prises à la caméra ne montrent pas de relief (étendue "
                               f"{relief:.2f}, minimum {config.ENROLL_PARALLAX:.2f}) : la personne doit "
                               "vraiment tourner la tête pour les poses « Gauche » et « Droite ». "
                               "Une photo ou un écran présenté à la caméra ne peut pas être enrôlé.",
                    "rejected": rejected})

        if len(embeddings) < MIN_VALID_PHOTOS:
            raise InvalidInput({
                "message": f"Visage exploitable sur {len(embeddings)} photo(s) seulement (minimum {MIN_VALID_PHOTOS}). "
                           "Utilisez des photos où la personne est nette, de face et bien éclairée.",
                "rejected": rejected})
        mean = np.mean(embeddings, axis=0)
        mean /= np.linalg.norm(mean)

        existing = store.find_by_name(clean_name)
        existing_count = existing.embeddings if existing else 0
        if existing_count:
            # Ajout à une personne existante : les photos doivent lui ressembler.
            sim_to_profile = engine.similarity_to_person(mean, existing.id)
            if sim_to_profile < SAME_PERSON_MIN_SIM:
                raise Conflict(f"Ces photos ne semblent pas montrer « {clean_name} » (similarité "
                               f"{sim_to_profile:.2f}). Vérifiez le nom ou les photos.")
        else:
            # Nouvelle personne : ce visage n'est pas déjà enregistré sous un autre nom.
            match = engine.match(mean)
            if match.person_id is not None and match.similarity >= DUPLICATE_SIM:
                raise Conflict(f"Ce visage est déjà enregistré sous le nom « {match.name} » "
                               f"(similarité {match.similarity:.2f}).")

        # Les photos sont aussi rangées dans dataset/<nom>/ : un ré-encodage complet
        # (src/02_encode_faces.py) conservera donc les personnes enrôlées via le web.
        # Dossiers réservés au compte du serveur (0700) quand le disque gère les droits Unix.
        config.DATASET_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        person_folder = config.DATASET_DIR / clean_name
        person_folder.mkdir(mode=0o700, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for i, (img, src) in enumerate(kept):
            cv2.imwrite(str(person_folder / f"{clean_name}_{src}_{stamp}_{i}.jpg"), img)

        # Une seule transaction en base locale, puis mise à jour de l'index FAISS à chaud.
        person = engine.add_person(clean_name, embeddings, source="web")
        self.repo.sync_person(person)
        total = existing_count + len(embeddings)
        message = (f"{len(embeddings)} photo(s) ajoutée(s) au profil de {clean_name} ({total} au total)."
                   if existing_count else
                   f"{clean_name} enrôlé(e) avec succès ({len(embeddings)}/{len(uploads)} photos validées).")
        return {"status": "success", "person_id": person.id, "name": clean_name, "added": len(embeddings),
                "total": total, "updated": bool(existing_count), "rejected": rejected, "message": message}

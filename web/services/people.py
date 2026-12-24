"""Personnes connues : liste, renommage, retrait, miniature du visage."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import cv2

from core import config
from core.engine import FaceEngine, normalize_name
from core.store import NameTaken, Person
from database.crud import Repository
from services.errors import Conflict, InvalidInput, NotFound

THUMB_SIZE = 160


def person_dir(name: str) -> Path | None:
    """dataset/<nom>/, ou None si le nom sortirait du dossier dataset."""
    folder = config.DATASET_DIR / name
    return folder if folder.resolve().parent == config.DATASET_DIR.resolve() else None


class PeopleService:
    def __init__(self, engine: FaceEngine, repo: Repository):
        self.engine, self.repo = engine, repo
        self.store = engine.store

    def get(self, person_id: str) -> Person:
        person = self.store.get_person(person_id)
        if person is None:
            raise NotFound("Personne inconnue.")
        return person

    def list(self, last_seen: dict[str, str]) -> list[dict]:
        return [{"id": p.id, "name": p.display_name, "count": p.embeddings,
                 "last_seen": last_seen.get(p.display_name),
                 "has_photo": p.has_thumbnail or (config.DATASET_DIR / p.display_name).is_dir()}
                for p in self.store.list_persons()]

    def delete(self, person_id: str) -> dict:
        """Droit à l'effacement : embeddings, miniature et photos sont effacés
        définitivement. Les pointages restent (sans lien vers la personne) jusqu'à
        la fin de leur durée de conservation (config.ATTENDANCE_RETENTION_DAYS)."""
        person = self.get(person_id)
        name = person.display_name
        self.engine.remove_person(person_id)
        self.repo.delete_person(person_id)
        photos = person_dir(name)
        if photos is not None and photos.is_dir():
            shutil.rmtree(photos)
        return {"status": "success", "name": name,
                "message": f"{name} a été retiré(e) : ses photos et empreintes de visage sont effacées."}

    def rename(self, person_id: str, raw_name: str) -> dict:
        """Son identifiant ne change pas : embeddings, miniature et pointages passés suivent."""
        person = self.get(person_id)
        try:
            new_name = normalize_name(raw_name)
        except ValueError as exc:
            raise InvalidInput(str(exc)) from exc
        old_dir, new_dir = person_dir(person.display_name), person_dir(new_name)
        # Vérifié AVANT de toucher à la base : un dossier dataset/<nouveau nom>/ qui
        # appartient à autre chose (photos laissées par le script d'encodage...) ferait
        # échouer le renommage du dossier après coup et laisserait base et disque incohérents.
        if (new_dir is not None and new_dir.exists() and old_dir is not None
                and not (old_dir.exists() and os.path.samefile(old_dir, new_dir))):
            raise Conflict(f"Le dossier dataset/{new_name}/ existe déjà : renommez-le ou déplacez-le d'abord.")
        try:
            renamed = self.engine.rename_person(person_id, new_name)
        except NameTaken as exc:
            raise Conflict(f"« {exc} » est déjà le nom d'une autre personne.") from exc
        except ValueError as exc:
            raise InvalidInput(str(exc)) from exc
        if old_dir is not None and new_dir is not None and old_dir.is_dir() and old_dir != new_dir:
            if new_dir.exists():
                # Seule la casse change sur un disque insensible à la casse (NTFS) : passage par un nom temporaire.
                tmp = old_dir.with_name(f"{old_dir.name}.renommage")
                old_dir.rename(tmp)
                old_dir = tmp
            old_dir.rename(new_dir)
        self.repo.sync_person(renamed)
        return {"status": "success", "person_id": renamed.id, "name": renamed.display_name,
                "message": f"{person.display_name} s'appelle maintenant {renamed.display_name}."}

    def thumbnail(self, person_id: str) -> bytes:
        """Miniature du visage, calculée une seule fois puis gardée en base locale."""
        person = self.get(person_id)
        jpeg = self.store.get_thumbnail(person_id)
        if jpeg is None:
            # b"" mémorise « aucun visage exploitable » : sans cela, chaque affichage
            # relancerait la détection sur 10 photos.
            jpeg = self._make_thumbnail(person) or b""
            self.store.set_thumbnail(person_id, jpeg)
        if not jpeg:
            raise NotFound("Aucune photo exploitable.")
        return jpeg

    def _make_thumbnail(self, person: Person) -> bytes | None:
        """Visage le plus proche du profil moyen de la personne, dans dataset/<nom>/ :
        « le plus grand visage » montrait parfois quelqu'un d'autre (arrière-plan)."""
        folder = person_dir(person.display_name)
        centroid = self.engine.person_centroid(person.id)
        if folder is None or not folder.is_dir() or centroid is None:
            return None
        photos = sorted(p for p in folder.iterdir() if p.suffix.lower() in config.IMAGE_EXTENSIONS)
        best, best_score = None, -1.0
        for path in photos[:10]:
            img = cv2.imread(str(path))
            if img is None:
                continue
            for face in self.engine.detect(img):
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
        crop = cv2.resize(crop[cy - side // 2:cy + side // 2, cx - side // 2:cx + side // 2], (THUMB_SIZE, THUMB_SIZE))
        return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()

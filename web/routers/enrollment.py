"""Enrôlement (réservé à l'admin). Fonctions `def` (et non `async def`) : FastAPI les
exécute dans un thread, l'extraction des embeddings ne bloque donc pas le serveur."""

from fastapi import APIRouter, Depends, File, Form, UploadFile

import auth
from deps import get_audit, get_enrollment
from services.audit import AuditLog
from services.enrollment import MAX_UPLOAD_BYTES, EnrollmentService, Upload, enrollment_limits

router = APIRouter(prefix="/api", tags=["enrôlement"])


@router.get("/config")
def config():
    return enrollment_limits()


@router.post("/check-face", dependencies=[Depends(auth.require_admin)])
def check_face(file: UploadFile = File(...), mode: str = Form("camera"),
               service: EnrollmentService = Depends(get_enrollment)):
    return service.check_face(file.file.read(MAX_UPLOAD_BYTES), mode)


@router.post("/enrollments", dependencies=[Depends(auth.require_admin)])
def enroll(name: str = Form(...), files: list[UploadFile] = File(...), source: str = Form("camera"),
           service: EnrollmentService = Depends(get_enrollment), audit: AuditLog = Depends(get_audit)):
    uploads = []
    for f in files:
        content = f.file.read(MAX_UPLOAD_BYTES + 1)
        uploads.append(Upload(f.filename or "photo", None if len(content) > MAX_UPLOAD_BYTES else content))
    result = service.enroll(name, uploads, source)
    audit.log("enroll", result["person_id"],
              f"{result['name']} : {result['added']} photo(s) {'ajoutée(s)' if result['updated'] else 'enrôlée(s)'}")
    return result

"""État du serveur."""

from fastapi import APIRouter, Depends, Request

import auth
from core.engine import FaceEngine
from database.crud import supabase_status
from deps import get_engine

router = APIRouter(tags=["système"])


@router.get("/health")
def health(request: Request, engine: FaceEngine = Depends(get_engine)):
    # Public pour la supervision (Docker, load balancer), mais sans détail :
    # le nombre de personnes ou le seuil ne regardent que l'opérateur connecté.
    if not auth.is_authenticated(request):
        return {"status": "ok"}
    people = engine.store.list_persons()
    return {"status": "ok", "people": len(people), "embeddings": sum(p.embeddings for p in people),
            "threshold": engine.threshold, "knn_k": engine.knn_k, "supabase": supabase_status()}

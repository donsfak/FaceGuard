"""Pointages : journal et statistiques du jour (tableau de bord), flux du scanner."""

from fastapi import APIRouter, Depends, WebSocket

from deps import get_dashboard
from engine.stream import websocket_endpoint
from services.dashboard import DashboardService

router = APIRouter(tags=["pointages"])


@router.get("/api/logs")
def logs(limit: int = 100, dashboard: DashboardService = Depends(get_dashboard)):
    return dashboard.payload(max(1, min(limit, 500)))


@router.websocket("/ws/detect")
async def detect(websocket: WebSocket):
    # Admin et lecteur : le scanner est le poste de pointage (session vérifiée dans stream.py).
    await websocket_endpoint(websocket, websocket.app.state.engine, websocket.app.state.repo)

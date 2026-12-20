"""
Règles métier des pointages, sans dépendance à FastAPI ni à la base :
elles sont donc testables seules (tests/test_attendance.py) et utilisées
par la plateforme web comme par src/03_recognize_webcam.py.

  - AttendanceGate : décide si un passage doit créer un pointage
      * une personne reconnue : un pointage par fenêtre (30 min par défaut) ;
      * une fraude (photo, écran) : une alerte par piste suivie, pas une
        par image analysée.
  - day_start_utc / compute_stats : statistiques sur la journée complète,
    dans le fuseau horaire configuré (avant : calculées sur les 100 derniers
    pointages seulement, avec une journée coupée en UTC).
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone, tzinfo
from zoneinfo import ZoneInfo

SPOOF_STATUS = "SPOOF (Photo)"


def is_suspicious(status) -> bool:
    status = (status or "").upper()
    return "SPOOF" in status or "FRAUDE" in status


class AttendanceGate:
    """État partagé par TOUTES les connexions WebSocket (un seul pointage par
    personne même si deux scanners la voient). Protégé par un verrou : le
    traitement des images tourne dans plusieurs threads."""

    def __init__(self, window_seconds: float, max_alerted_tracks: int = 10_000):
        self.window_seconds = window_seconds
        self.max_alerted_tracks = max_alerted_tracks
        self._last_entry: dict[str, float] = {}
        self._alerted_tracks: set[int] = set()
        self._lock = threading.Lock()

    def should_log_entry(self, name: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        with self._lock:
            last = self._last_entry.get(name)
            if last is not None and now - last < self.window_seconds:
                return False
            self._last_entry[name] = now
            return True

    def restore(self, store, now: float | None = None) -> int:
        """Recharge les pointages de la dernière fenêtre depuis la base locale.
        Sans cela, un redémarrage du serveur oubliait qui venait d'être pointé
        et la même personne était pointée une seconde fois. Retourne le nombre
        de personnes restaurées."""
        now = time.time() if now is None else now
        start = datetime.fromtimestamp(now - self.window_seconds, tz=timezone.utc)
        restored = 0
        # attendance_since : du plus récent au plus ancien -> on garde le plus récent par personne.
        for row in store.attendance_since(start):
            if is_suspicious(row.get("liveness_status")):
                continue
            key = row.get("person_id") or row.get("user_name")
            ts = parse_timestamp(row.get("timestamp"))
            with self._lock:
                if key and ts and key not in self._last_entry:
                    self._last_entry[key] = ts.timestamp()
                    restored += 1
        return restored

    def should_log_spoof(self, track_id: int) -> bool:
        with self._lock:
            if track_id in self._alerted_tracks:
                return False
            if len(self._alerted_tracks) >= self.max_alerted_tracks:
                self._alerted_tracks.clear()  # borne mémoire ; les id de piste ne se répètent pas
            self._alerted_tracks.add(track_id)
            return True


def local_tz(name: str = "") -> tzinfo:
    """Fuseau configuré, sinon celui du serveur."""
    if name:
        return ZoneInfo(name)
    return datetime.now().astimezone().tzinfo


def day_start_utc(tz: tzinfo, now: datetime | None = None) -> datetime:
    """Minuit du jour courant dans le fuseau `tz`, exprimé en UTC."""
    now = now or datetime.now(timezone.utc)
    local_midnight = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return local_midnight.astimezone(timezone.utc)


def parse_timestamp(value) -> datetime | None:
    """ISO 8601 -> datetime avec fuseau. Un horodatage sans fuseau (anciennes
    lignes écrites par src/03_recognize_webcam.py) est lu en heure locale."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.astimezone()


def compute_stats(today_logs: list[dict], registered: list[str]) -> dict:
    """today_logs : pointages depuis minuit (fraudes comprises)."""
    entries = [log for log in today_logs if not is_suspicious(log.get("liveness_status"))]
    present = sorted({log.get("user_name") for log in entries if log.get("user_name")})
    return {
        "today": len(entries),
        "present_today": present,
        "absent_today": [p for p in registered if p not in present],
        "registered": len(registered),
        "alerts": len(today_logs) - len(entries),
    }

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from core.attendance import AttendanceGate, compute_stats, day_start_utc, parse_timestamp


def test_une_personne_est_pointee_une_fois_par_fenetre():
    gate = AttendanceGate(window_seconds=1800)
    assert gate.should_log_entry("alice", now=0)
    assert not gate.should_log_entry("alice", now=10)        # avant : re-pointée toutes les 10 s
    assert not gate.should_log_entry("alice", now=1799)
    assert gate.should_log_entry("bob", now=10)              # chaque personne a sa fenêtre
    assert gate.should_log_entry("alice", now=1800)


def test_fenetre_conservee_apres_redemarrage(store):
    # Bug constaté en conditions réelles : pointé à 22:10, serveur redémarré,
    # pointé de nouveau à 22:16 malgré la fenêtre de 30 min.
    now = datetime.now(timezone.utc)
    store.add_attendance("falibeta", "VIVANT", 0.67, person_id=None,
                         timestamp=(now - timedelta(minutes=6)).isoformat(timespec="seconds"))
    store.add_attendance("kadi", "VIVANT", 0.8, timestamp=(now - timedelta(minutes=45)).isoformat(timespec="seconds"))
    store.add_attendance("oyetola", "SPOOF (Photo)", 0.4, timestamp=now.isoformat(timespec="seconds"))
    gate = AttendanceGate(window_seconds=1800)                # « nouveau » serveur
    assert gate.restore(store) == 1
    assert not gate.should_log_entry("falibeta")              # encore dans la fenêtre
    assert gate.should_log_entry("kadi")                      # fenêtre écoulée
    assert gate.should_log_entry("oyetola")                   # une alerte n'est pas un pointage


def test_une_fraude_ne_cree_qu_une_alerte_par_piste():
    gate = AttendanceGate(window_seconds=1800)
    assert gate.should_log_spoof(7)
    assert not gate.should_log_spoof(7)
    assert gate.should_log_spoof(8)


def test_debut_de_journee_dans_le_fuseau_configure():
    # 23h30 UTC le 20 = 00h30 le 21 à Paris : la journée parisienne a commencé à 23h UTC.
    now = datetime(2026, 12, 20, 23, 30, tzinfo=timezone.utc)
    assert day_start_utc(ZoneInfo("Europe/Paris"), now) == datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)
    assert day_start_utc(ZoneInfo("Africa/Abidjan"), now) == datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)


def test_horodatage_sans_fuseau_lu_en_heure_locale():
    assert parse_timestamp("2026-09-30T10:23:55").tzinfo is not None
    assert parse_timestamp("2026-09-30T10:23:55+00:00") == datetime(2026, 9, 30, 10, 23, 55, tzinfo=timezone.utc)
    assert parse_timestamp("pas une date") is None
    assert parse_timestamp(None) is None


def test_statistiques_sur_toute_la_journee():
    logs = (
        [{"user_name": "alice", "liveness_status": "VIVANT"}] * 150      # plus que les 100 lignes d'avant
        + [{"user_name": "bob", "liveness_status": "VIVANT"}]
        + [{"user_name": "Inconnu", "liveness_status": "SPOOF (Photo)"}] * 2
    )
    stats = compute_stats(logs, ["alice", "bob", "carla"])
    assert stats["today"] == 151
    assert stats["present_today"] == ["alice", "bob"]
    assert stats["absent_today"] == ["carla"]
    assert stats["alerts"] == 2
    assert stats["registered"] == 3


def test_pointages_du_jour_seulement(store):
    store.add_attendance("alice", "VIVANT", 0.9, timestamp="2020-01-01T08:00:00+00:00")
    store.add_attendance("bob", "VIVANT", 0.8)
    rows = store.attendance_since(day_start_utc(ZoneInfo("Europe/Paris")))
    assert [r["user_name"] for r in rows] == ["bob"]

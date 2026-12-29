import logging
import threading

from app import repository
from app.db import get_connection

logger = logging.getLogger(__name__)

RETENTION_DAYS = 90
JOB_INTERVAL_SECONDS = 24 * 60 * 60


def purge_retention() -> int:
    conn = get_connection()
    try:
        deleted = repository.purge_old_scans(conn, RETENTION_DAYS)
        if deleted > 0:
            repository.rotate_ip_hash_salt(conn)
        return deleted
    finally:
        conn.close()


def run_maintenance() -> tuple[int, int]:
    conn = get_connection()
    try:
        aggregated = repository.aggregate_daily(conn)
        repository.purge_expired_sessions(conn)
    finally:
        conn.close()
    deleted = purge_retention()
    return aggregated, deleted


def _job_loop(stop_event: threading.Event, interval: float = JOB_INTERVAL_SECONDS) -> None:
    while not stop_event.wait(interval):
        try:
            run_maintenance()
        except Exception:
            logger.exception("background job failed")


def start_jobs(interval: float = JOB_INTERVAL_SECONDS) -> tuple[threading.Thread, threading.Event]:
    stop_event = threading.Event()
    thread = threading.Thread(target=_job_loop, args=(stop_event, interval), daemon=True)
    thread.start()
    return thread, stop_event

import logging
import threading
import time

from app import repository
from app.db import get_connection

logger = logging.getLogger(__name__)

RETENTION_DAYS = 90
JOB_INTERVAL_SECONDS = 24 * 60 * 60


def purge_retention() -> int:
    conn = get_connection()
    try:
        deleted = repository.purge_old_scans(conn, RETENTION_DAYS)
        repository.rotate_ip_hash_salt(conn)
        return deleted
    finally:
        conn.close()


def _job_loop() -> None:
    while True:
        try:
            purge_retention()
        except Exception:
            logger.exception("retention purge failed")
        time.sleep(JOB_INTERVAL_SECONDS)


def start_jobs() -> threading.Thread:
    thread = threading.Thread(target=_job_loop, daemon=True)
    thread.start()
    return thread

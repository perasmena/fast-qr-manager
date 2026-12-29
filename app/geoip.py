import logging
import os
import threading
import time

try:
    import maxminddb
except ImportError:
    maxminddb = None

logger = logging.getLogger(__name__)

MISSING_RETRY_SECONDS = 30.0

_lock = threading.Lock()
_reader = None
_reader_meta: tuple[str, int, int] | None = None
_missing_until: tuple[str, float] | None = None


def _get_reader(db_path: str):
    global _reader, _reader_meta, _missing_until
    if maxminddb is None or not db_path:
        return None
    now = time.monotonic()
    with _lock:
        if _missing_until is not None and _missing_until[0] == db_path and now < _missing_until[1]:
            return None
        try:
            st = os.stat(db_path)
            meta = (db_path, st.st_ino, st.st_mtime_ns)
        except OSError:
            if _reader is not None and _reader_meta and _reader_meta[0] == db_path:
                try:
                    _reader.close()
                except Exception:
                    logger.debug("failed to close geoip reader", exc_info=True)
                _reader = None
                _reader_meta = None
            _missing_until = (db_path, now + MISSING_RETRY_SECONDS)
            return None

        if _reader is not None and _reader_meta == meta:
            return _reader

        if _reader is not None:
            try:
                _reader.close()
            except Exception:
                logger.debug("failed to close geoip reader", exc_info=True)
            _reader = None
            _reader_meta = None

        try:
            _reader = maxminddb.open_database(db_path)
            _reader_meta = meta
            _missing_until = None
        except Exception:
            logger.debug("geoip database unavailable at %s", db_path, exc_info=True)
            _reader = None
            _reader_meta = None
            _missing_until = (db_path, now + MISSING_RETRY_SECONDS)
        return _reader


def country_from_ip(ip: str | None, db_path: str) -> str | None:
    if not ip:
        return None
    reader = _get_reader(db_path)
    if reader is None:
        return None
    try:
        record = reader.get(ip)
    except Exception:
        logger.debug("geoip lookup failed for ip", exc_info=True)
        return None
    if not record:
        return None
    return record.get("country", {}).get("iso_code")

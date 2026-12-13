import logging
import threading

try:
    import maxminddb
except ImportError:
    maxminddb = None

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_reader = None
_reader_path = None


def _get_reader(db_path: str):
    global _reader, _reader_path
    with _lock:
        if _reader is not None and _reader_path == db_path:
            return _reader
        if _reader is not None:
            try:
                _reader.close()
            except Exception:
                logger.debug("failed to close geoip reader", exc_info=True)
            _reader = None
        if maxminddb is None or not db_path:
            return None
        try:
            _reader = maxminddb.open_database(db_path)
            _reader_path = db_path
        except Exception:
            logger.debug("geoip database unavailable at %s", db_path, exc_info=True)
            _reader = None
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

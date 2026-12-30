#!/bin/sh
# Encrypted daily backup of the SQLite database to EU object storage via rclone.
# Requires: BACKUP_REMOTE (rclone remote:bucket), BACKUP_AGE_PUBLIC_KEY (age1... recipient).
# Optional: BACKUP_DB_PATH (if set, backs up a local SQLite file instead of exec'ing into Docker).
# Optional: BACKUP_PRUNE_REMOTE=1 to delete remote backups older than 30d (prefer bucket lifecycle
#           rules + append-only/put-only IAM credentials so a compromised host cannot wipe backups).
set -eu

cd "$(dirname "$0")/.."
: "${BACKUP_REMOTE:?set BACKUP_REMOTE}"
: "${BACKUP_AGE_PUBLIC_KEY:?set BACKUP_AGE_PUBLIC_KEY}"

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

mkdir -p "$TMP/snapshot"

if [ -n "${BACKUP_DB_PATH:-}" ]; then
  python3 -c '
import sqlite3, sys
src = sqlite3.connect(sys.argv[1], timeout=30.0)
src.execute("PRAGMA busy_timeout=10000")
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close()
src.close()
' "$BACKUP_DB_PATH" "$TMP/snapshot/fast-qr-manager.db"
else
  docker compose -f docker-compose.prod.yml exec -T app python -c '
import os, sqlite3, sys, tempfile
db_path = os.environ.get("DATABASE_PATH", "/srv/app/data/fast-qr-manager.db")
with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
    src = sqlite3.connect(db_path, timeout=30.0)
    src.execute("PRAGMA busy_timeout=10000")
    dst = sqlite3.connect(tmp.name)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    with open(tmp.name, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            sys.stdout.buffer.write(chunk)
' > "$TMP/snapshot/fast-qr-manager.db"
fi

# Verify snapshot integrity before archiving and uploading
python3 -c '
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
try:
    res = conn.execute("PRAGMA quick_check").fetchone()
    if not res or res[0] != "ok":
        print(f"backup quick_check failed: {res}", file=sys.stderr)
        sys.exit(1)
finally:
    conn.close()
' "$TMP/snapshot/fast-qr-manager.db"

tar -czf "$TMP/backup.tar.gz" -C "$TMP/snapshot" fast-qr-manager.db
age -r "$BACKUP_AGE_PUBLIC_KEY" -o "$TMP/backup.tar.gz.age" "$TMP/backup.tar.gz"

rclone copyto "$TMP/backup.tar.gz.age" "$BACKUP_REMOTE/backups/$STAMP.tar.gz.age"
if [ "${BACKUP_PRUNE_REMOTE:-0}" = "1" ]; then
  rclone delete "$BACKUP_REMOTE/backups" --min-age 30d
fi

echo "backup uploaded: backups/$STAMP.tar.gz.age"

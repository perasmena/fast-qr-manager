#!/bin/sh
# Encrypted daily backup of the SQLite database to EU object storage via rclone.
# Requires: BACKUP_REMOTE (rclone remote:bucket), BACKUP_AGE_PUBLIC_KEY (age1... recipient).
# Optional: BACKUP_DB_PATH (if set, backs up a local SQLite file instead of exec'ing into Docker).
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
src = sqlite3.connect(sys.argv[1])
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
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(tmp.name)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    with open(tmp.name, "rb") as fh:
        sys.stdout.buffer.write(fh.read())
' > "$TMP/snapshot/fast-qr-manager.db"
fi

tar -czf "$TMP/backup.tar.gz" -C "$TMP/snapshot" fast-qr-manager.db
age -r "$BACKUP_AGE_PUBLIC_KEY" -o "$TMP/backup.tar.gz.age" "$TMP/backup.tar.gz"

rclone copyto "$TMP/backup.tar.gz.age" "$BACKUP_REMOTE/backups/$STAMP.tar.gz.age"
rclone delete "$BACKUP_REMOTE/backups" --min-age 30d

echo "backup uploaded: backups/$STAMP.tar.gz.age (30-day retention)"

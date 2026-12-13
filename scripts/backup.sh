#!/bin/sh
# Encrypted daily backup of the SQLite database to EU object storage via rclone.
# Requires: BACKUP_REMOTE (rclone remote:bucket), BACKUP_PASSPHRASE (age passphrase).
set -eu

cd "$(dirname "$0")/.."
: "${BACKUP_REMOTE:?set BACKUP_REMOTE}"
: "${BACKUP_PASSPHRASE:?set BACKUP_PASSPHRASE}"

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

cp data/fast-qr-manager.db "$TMP/fast-qr-manager.db"
[ -f data/fast-qr-manager.db-wal ] && cp data/fast-qr-manager.db-wal "$TMP/"
[ -f data/fast-qr-manager.db-shm ] && cp data/fast-qr-manager.db-shm "$TMP/"

tar -czf "$TMP/backup.tar.gz" -C "$TMP" .
rm -f "$TMP"/fast-qr-manager.db*

age -p -o "$TMP/backup.tar.gz.age" "$TMP/backup.tar.gz" <<< "$BACKUP_PASSPHRASE"

rclone copy "$TMP/backup.tar.gz.age" "$BACKUP_REMOTE/backups/$STAMP.tar.gz.age"
rclone delete "$BACKUP_REMOTE/backups" --min-age 30d

echo "backup uploaded: backups/$STAMP.tar.gz.age (30-day retention)"

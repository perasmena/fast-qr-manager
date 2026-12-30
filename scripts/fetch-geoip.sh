#!/bin/sh
# Downloads a GeoLite2-Country (or compatible) mmdb into geoip/geoip.mmdb.
# Requires GEOIP_LICENSE_KEY (MaxMind license key) or a direct URL in GEOIP_MMDB_URL.
# Optional: GEOIP_SHA256 (expected hex SHA-256 digest when using GEOIP_MMDB_URL).
set -eu

cd "$(dirname "$0")/.."
mkdir -p geoip

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

verify_sha256() {
  file_path="$1"
  expected="$2"
  python3 -c '
import hashlib, sys
h = hashlib.sha256()
with open(sys.argv[1], "rb") as fh:
    while True:
        chunk = fh.read(65536)
        if not chunk:
            break
        h.update(chunk)
actual = h.hexdigest().lower()
expected = sys.argv[2].strip().split()[0].lower()
if actual != expected:
    print(f"SHA-256 mismatch: expected {expected}, got {actual}", file=sys.stderr)
    sys.exit(1)
' "$file_path" "$expected"
}

safe_extract_mmdb() {
  archive="$1"
  # Reject absolute paths or parent-directory traversal entries before extracting
  if tar -tzf "$archive" | grep -Eq '(^/|^\.\./|/\.\./|/\.\.$)'; then
    echo "unsafe path in GeoIP archive" >&2
    exit 1
  fi
  tar --no-same-owner --no-same-permissions -xzf "$archive" -C "$TMP"
  FOUND=$(find "$TMP" -type f -name '*.mmdb' | head -n 1)
  [ -n "$FOUND" ] || { echo "no .mmdb file found in archive" >&2; exit 1; }
  mv "$FOUND" "$TMP/geoip.mmdb"
}

if [ -n "${GEOIP_MMDB_URL:-}" ]; then
  case "$GEOIP_MMDB_URL" in
    *.mmdb)
      curl -fsSL "$GEOIP_MMDB_URL" -o "$TMP/geoip.mmdb"
      if [ -n "${GEOIP_SHA256:-}" ]; then
        verify_sha256 "$TMP/geoip.mmdb" "$GEOIP_SHA256"
      fi
      ;;
    *)
      curl -fsSL "$GEOIP_MMDB_URL" -o "$TMP/geoip.tar.gz"
      if [ -n "${GEOIP_SHA256:-}" ]; then
        verify_sha256 "$TMP/geoip.tar.gz" "$GEOIP_SHA256"
      fi
      safe_extract_mmdb "$TMP/geoip.tar.gz"
      ;;
  esac
else
  : "${GEOIP_LICENSE_KEY:?set GEOIP_LICENSE_KEY or GEOIP_MMDB_URL}"
  printf 'url = "https://download.maxmind.com/app/geoip_download?edition_id=GeoLite2-Country&license_key=%s&suffix=tar.gz"\n' \
    "$GEOIP_LICENSE_KEY" | curl -fsSL -K - -o "$TMP/geoip.tar.gz"
  printf 'url = "https://download.maxmind.com/app/geoip_download?edition_id=GeoLite2-Country&license_key=%s&suffix=tar.gz.sha256"\n' \
    "$GEOIP_LICENSE_KEY" | curl -fsSL -K - -o "$TMP/geoip.tar.gz.sha256"
  verify_sha256 "$TMP/geoip.tar.gz" "$(cat "$TMP/geoip.tar.gz.sha256")"
  safe_extract_mmdb "$TMP/geoip.tar.gz"
fi

mv "$TMP/geoip.mmdb" geoip/geoip.mmdb
echo "geoip db ready: geoip/geoip.mmdb"

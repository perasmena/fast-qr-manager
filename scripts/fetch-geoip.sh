#!/bin/sh
# Downloads a GeoLite2-Country (or compatible) mmdb into geoip/geoip.mmdb.
# Requires GEOIP_LICENSE_KEY (MaxMind license key) or a direct URL in GEOIP_MMDB_URL.
set -eu

cd "$(dirname "$0")/.."
mkdir -p geoip

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

if [ -n "${GEOIP_MMDB_URL:-}" ]; then
  case "$GEOIP_MMDB_URL" in
    *.mmdb)
      curl -fsSL "$GEOIP_MMDB_URL" -o "$TMP/geoip.mmdb"
      ;;
    *)
      curl -fsSL "$GEOIP_MMDB_URL" -o "$TMP/geoip.tar.gz"
      tar --no-same-owner --no-same-permissions -xzf "$TMP/geoip.tar.gz" -C "$TMP"
      FOUND=$(find "$TMP" -type f -name '*.mmdb' | head -n 1)
      [ -n "$FOUND" ] || { echo "no .mmdb file found in archive" >&2; exit 1; }
      mv "$FOUND" "$TMP/geoip.mmdb"
      ;;
  esac
else
  : "${GEOIP_LICENSE_KEY:?set GEOIP_LICENSE_KEY or GEOIP_MMDB_URL}"
  printf 'url = "https://download.maxmind.com/app/geoip_download?edition_id=GeoLite2-Country&license_key=%s&suffix=tar.gz"\n' \
    "$GEOIP_LICENSE_KEY" | curl -fsSL -K - -o "$TMP/geoip.tar.gz"
  tar --no-same-owner --no-same-permissions -xzf "$TMP/geoip.tar.gz" -C "$TMP"
  FOUND=$(find "$TMP" -type f -name '*.mmdb' | head -n 1)
  [ -n "$FOUND" ] || { echo "no .mmdb file found in archive" >&2; exit 1; }
  mv "$FOUND" "$TMP/geoip.mmdb"
fi

mv "$TMP/geoip.mmdb" geoip/geoip.mmdb
echo "geoip db ready: geoip/geoip.mmdb"

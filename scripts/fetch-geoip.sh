#!/bin/sh
# Downloads a GeoLite2-Country (or compatible) mmdb into data/geoip.mmdb.
# Requires GEOIP_LICENSE_KEY (MaxMind license key) or a direct URL in GEOIP_MMDB_URL.
set -eu

cd "$(dirname "$0")/.."
mkdir -p data

if [ -n "${GEOIP_MMDB_URL:-}" ]; then
  curl -fsSL "$GEOIP_MMDB_URL" -o data/geoip.mmdb.tar.gz
else
  : "${GEOIP_LICENSE_KEY:?set GEOIP_LICENSE_KEY or GEOIP_MMDB_URL}"
  curl -fsSL "https://download.maxmind.com/app/geoip_download?edition_id=GeoLite2-Country&license_key=${GEOIP_LICENSE_KEY}&suffix=tar.gz" -o data/geoip.mmdb.tar.gz
fi

tar -xzf data/geoip.mmdb.tar.gz -C data --wildcards '*/GeoLite2-Country.mmdb' --strip-components=1
rm -f data/geoip.mmdb.tar.gz
mv data/GeoLite2-Country.mmdb data/geoip.mmdb
echo "geoip db ready: data/geoip.mmdb"

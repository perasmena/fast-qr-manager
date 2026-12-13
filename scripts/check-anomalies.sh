#!/bin/sh
# Sticker-over attack & anomaly check via GET /api/monitoring/anomalies.
# Run from cron (e.g. hourly); exits non-zero and prints alert JSON when anomalies are detected.
# Requires: BASE_URL, ADMIN_USER, ADMIN_PASSWORD.
# Optional: WINDOW_HOURS (default 24), MIN_SCANS (default 10), EXPECTED_COUNTRIES (e.g. DE,AT,CH).
set -eu

: "${BASE_URL:?set BASE_URL}"
: "${ADMIN_USER:?set ADMIN_USER}"
: "${ADMIN_PASSWORD:?set ADMIN_PASSWORD}"

BASE="${BASE_URL%/}"
WINDOW_HOURS="${WINDOW_HOURS:-24}"
MIN_SCANS="${MIN_SCANS:-10}"

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
JAR="$TMP/cookies.txt"

# Authenticate without exposing ADMIN_PASSWORD on the process command line
python3 -c '
import os, urllib.parse
print(urllib.parse.urlencode({
    "username": os.environ["ADMIN_USER"],
    "password": os.environ["ADMIN_PASSWORD"],
}))
' | curl -fsS -c "$JAR" -o /dev/null --max-time 10 \
  -H 'Content-Type: application/x-www-form-urlencoded' \
  --data-binary @- "$BASE/admin/login"

QUERY="window_hours=${WINDOW_HOURS}&min_scans=${MIN_SCANS}"
if [ -n "${EXPECTED_COUNTRIES:-}" ]; then
  QUERY="${QUERY}&expected_countries=${EXPECTED_COUNTRIES}"
fi

BODY=$(curl -fsS -b "$JAR" --max-time 10 "$BASE/api/monitoring/anomalies?${QUERY}")
printf '%s' "$BODY" | python3 -c '
import json, sys
data = json.load(sys.stdin)
if data.get("status") != "ok":
    print(json.dumps(data, indent=2), file=sys.stderr)
    sys.exit(1)
print("ok")
'

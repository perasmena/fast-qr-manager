#!/bin/sh
# Sticker-over attack & anomaly check via GET /api/monitoring/anomalies.
# Run from cron (e.g. hourly); exits non-zero and prints alert JSON when anomalies are detected.
# Preferred auth: BASE_URL, MONITORING_TOKEN (read-only Bearer token).
# Legacy fallback: BASE_URL, ADMIN_USER, ADMIN_PASSWORD.
# Optional: WINDOW_HOURS (default 24), MIN_SCANS (default 10), EXPECTED_COUNTRIES (e.g. DE,AT,CH).
set -eu

: "${BASE_URL:?set BASE_URL}"

BASE="${BASE_URL%/}"
WINDOW_HOURS="${WINDOW_HOURS:-24}"
MIN_SCANS="${MIN_SCANS:-10}"

QUERY=$(WINDOW_HOURS="$WINDOW_HOURS" MIN_SCANS="$MIN_SCANS" EXPECTED_COUNTRIES="${EXPECTED_COUNTRIES:-}" python3 -c '
import os, urllib.parse
params = {
    "window_hours": os.environ["WINDOW_HOURS"],
    "min_scans": os.environ["MIN_SCANS"],
}
if os.environ.get("EXPECTED_COUNTRIES"):
    params["expected_countries"] = os.environ["EXPECTED_COUNTRIES"]
print(urllib.parse.urlencode(params))
')

if [ -n "${MONITORING_TOKEN:-}" ]; then
  # Pass Bearer token via curl config on stdin so it never appears in process args
  BODY=$(printf 'header = "Authorization: Bearer %s"\n' "$MONITORING_TOKEN" \
    | curl -fsS -K - --max-time 10 "$BASE/api/monitoring/anomalies?${QUERY}")
else
  : "${ADMIN_USER:?set MONITORING_TOKEN (preferred) or ADMIN_USER + ADMIN_PASSWORD}"
  : "${ADMIN_PASSWORD:?set MONITORING_TOKEN (preferred) or ADMIN_USER + ADMIN_PASSWORD}"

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

  BODY=$(curl -fsS -b "$JAR" --max-time 10 "$BASE/api/monitoring/anomalies?${QUERY}")
fi

printf '%s' "$BODY" | python3 -c '
import json, sys
data = json.load(sys.stdin)
if data.get("status") != "ok":
    print(json.dumps(data, indent=2), file=sys.stderr)
    sys.exit(1)
print("ok")
'

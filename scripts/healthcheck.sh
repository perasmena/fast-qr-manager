#!/bin/sh
# Uptime + canary check. Run from cron every 5 minutes; alert on failure.
# CANARY_SLUG: a dedicated code whose destination is a stable page.
set -eu

: "${BASE_URL:?set BASE_URL}"
: "${CANARY_SLUG:?set CANARY_SLUG}"

BASE="${BASE_URL%/}"
curl -fsS -o /dev/null --max-time 10 "$BASE/healthz"
code=$(curl -sS -o /dev/null --max-time 10 -w '%{http_code}' "$BASE/q/$CANARY_SLUG")
case "$code" in
  302|303) echo "ok" ;;
  *) echo "canary check failed: HTTP $code" >&2; exit 1 ;;
esac

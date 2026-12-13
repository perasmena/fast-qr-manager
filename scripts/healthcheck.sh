#!/bin/sh
# Uptime + canary check. Run from cron every 5 minutes; alert on failure.
# CANARY_SLUG: a dedicated code whose destination is a stable page.
set -eu

: "${BASE_URL:?set BASE_URL}"
: "${CANARY_SLUG:?set CANARY_SLUG}"

curl -fsS -o /dev/null --max-time 10 "$BASE_URL/healthz"
curl -fsS -o /dev/null --max-time 10 -w '' "$BASE_URL/q/$CANARY_SLUG" -L --max-redirs 0 -o /dev/null -w '%{http_code}' | grep -q '^30[23]$'
echo "ok"

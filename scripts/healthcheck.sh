#!/bin/sh
# Uptime, canary redirect, and latency check. Run from cron every 5 minutes; alert on failure.
# CANARY_SLUG: a dedicated code whose destination is a stable page.
# MAX_LATENCY_MS: maximum acceptable canary redirect latency in milliseconds (default: 300).
set -eu

: "${BASE_URL:?set BASE_URL}"
: "${CANARY_SLUG:?set CANARY_SLUG}"
MAX_LATENCY_MS="${MAX_LATENCY_MS:-300}"

BASE="${BASE_URL%/}"
curl -fsS -o /dev/null --max-time 10 "$BASE/healthz"
result=$(curl -sS -o /dev/null --max-time 10 -w '%{http_code} %{time_total}' "$BASE/q/$CANARY_SLUG")
code=$(printf '%s' "$result" | awk '{print $1}')
latency_ms=$(printf '%s' "$result" | awk '{printf "%d", $2 * 1000}')

case "$code" in
  302|303) ;;
  *) echo "canary check failed: HTTP $code" >&2; exit 1 ;;
esac

if [ "$latency_ms" -gt "$MAX_LATENCY_MS" ]; then
  echo "canary latency too high: ${latency_ms}ms > ${MAX_LATENCY_MS}ms" >&2
  exit 1
fi

echo "ok (${latency_ms}ms)"

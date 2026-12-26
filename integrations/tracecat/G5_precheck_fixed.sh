#!/bin/bash
echo "=== G5 Pre-check: Infrastructure & Prerequisites ==="

# 1. PostgreSQL
docker ps --filter name=threathunter-postgres-1 --format '{{.Status}}' | grep -q healthy && echo "✓ PostgreSQL healthy" || { echo "✗ PostgreSQL unhealthy"; exit 1; }

# 2. Tracecat
TRACECAT_COUNT=$(docker ps --filter label=com.docker.compose.project=threathunter-tracecat | wc -l)
echo "✓ Tracecat containers: $((TRACECAT_COUNT-1))"

# 3. Migrations
MIG_COUNT=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT count(*) FROM soc.schema_migrations" 2>/dev/null | tr -d ' ')
echo "✓ Migrations applied: $MIG_COUNT"
[ "$MIG_COUNT" -ge 6 ] || { echo "✗ Expected ≥6 migrations"; exit 1; }

# 4. APIs
curl -sf http://127.0.0.1:8088/health/live >/dev/null && echo "✓ Backend API reachable" || { echo "✗ Backend API down"; exit 1; }
curl -sf http://127.0.0.1:8089/api/health >/dev/null && echo "✓ Tracecat API healthy" || { echo "✗ Tracecat unhealthy"; exit 1; }

# 5. Alert exists
RUNTIME=/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json
TOKEN=$(python3 -c "import json; creds=json.load(open('$RUNTIME'))['credentials']; print([k for k,v in creds.items() if v['role']=='operator'][0])")
ALERT_COUNT=$(curl -s "http://127.0.0.1:8088/api/v1/alerts?source=sandbox-app&from=2026-12-20T00:00:00Z&to=2026-12-21T00:00:00Z" -H "Authorization: Bearer $TOKEN" | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('data',[])))")
echo "✓ Alerts available: $ALERT_COUNT (need ≥1)"
[ "$ALERT_COUNT" -ge 1 ] || { echo "✗ No alerts"; exit 1; }

echo "=== ✅ All Pre-checks PASSED ==="

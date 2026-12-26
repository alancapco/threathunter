#!/bin/bash
echo "=== G5 Pre-check: Infrastructure & Prerequisites ==="

# 1. Verify PostgreSQL
echo -n "PostgreSQL status: "
docker ps --filter name=threathunter-postgres-1 --format '{{.Status}}' | grep -q healthy && echo "✓ healthy" || { echo "✗ not healthy"; exit 1; }

# 2. Verify Tracecat containers
echo -n "Tracecat containers: "
TRACECAT_COUNT=$(docker ps --filter label=com.docker.compose.project=threathunter-tracecat --format '{{.Names}}' | wc -l)
echo "$TRACECAT_COUNT running (expect ≥16)"
[ "$TRACECAT_COUNT" -ge 16 ] || { echo "✗ insufficient containers"; exit 1; }

# 3. Verify migrations
echo -n "Migrations applied: "
MIGRATIONS=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT string_agg(version,', ') FROM soc.schema_migrations ORDER BY applied_at" 2>/dev/null)
echo "$MIGRATIONS"
[[ "$MIGRATIONS" == *"002"* ]] && [[ "$MIGRATIONS" == *"006"* ]] || { echo "✗ migrations incomplete"; exit 1; }

# 4. Verify Backend API
echo -n "Backend API (8088): "
curl -sf http://127.0.0.1:8088/health/live >/dev/null 2>&1 && echo "✓ reachable" || { echo "✗ unreachable"; exit 1; }

# 5. Verify Tracecat API
echo -n "Tracecat API (8089): "
curl -sf http://127.0.0.1:8089/api/health >/dev/null 2>&1 && echo "✓ healthy" || { echo "✗ unhealthy"; exit 1; }

# 6. Verify alert exists (G3 prerequisite)
RUNTIME=/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json
if [ ! -f "$RUNTIME" ]; then echo "✗ $RUNTIME not found"; exit 1; fi

TOKEN=$(python3 -c "import json; creds=json.load(open('$RUNTIME'))['credentials']; print([k for k,v in creds.items() if v['role']=='operator'][0])" 2>/dev/null)
if [ -z "$TOKEN" ]; then echo "✗ failed to extract operator token"; exit 1; fi

echo -n "Alert count (G3): "
ALERT_COUNT=$(curl -s "http://127.0.0.1:8088/api/v1/alerts?source=sandbox-app&from=2026-12-20T00:00:00Z&to=2026-12-21T00:00:00Z" -H "Authorization: Bearer $TOKEN" 2>/dev/null | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('data',[])))" 2>/dev/null)
echo "$ALERT_COUNT (need ≥1)"
[ "$ALERT_COUNT" -ge 1 ] || { echo "✗ no alerts found"; exit 1; }

echo "=== ✅ All Pre-checks PASSED ==="

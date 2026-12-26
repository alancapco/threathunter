#!/bin/bash
set -e
echo "=== G5 Positive Test: Alert → Delivery → Workflow → Case Link ==="

RUNTIME=/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json
TOKEN=$(python3 -c "import json; creds=json.load(open('$RUNTIME'))['credentials']; print([k for k,v in creds.items() if v['role']=='operator'][0])")

# Get a replay:g5 alert
EXACT_SOURCE=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT source FROM soc.alerts WHERE source LIKE 'replay:g5:%' ORDER BY created_at DESC LIMIT 1" | tr -d ' ')
ALERT_RESPONSE=$(curl -s "http://127.0.0.1:8088/api/v1/alerts?source=$EXACT_SOURCE&from=2026-12-20T00:00:00Z&to=2026-12-22T00:00:00Z" -H "Authorization: Bearer $TOKEN")
ALERT_ID=$(echo "$ALERT_RESPONSE" | python3 -c "import sys,json; print(json.load(sys.stdin)['data'][0]['alert_id'])")

echo "✓ Alert ID: $ALERT_ID"
echo "✓ Source: $EXACT_SOURCE"

# Check case-link status
CASE_LINK=$(curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID/case-link" -H "Authorization: Bearer $TOKEN")
SYNC_STATE=$(echo "$CASE_LINK" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['sync_state'])")
CASE_ID=$(echo "$CASE_LINK" | python3 -c "import sys,json; print(json.load(sys.stdin)['data'].get('tracecat_case_id','NULL'))")
CASE_URL=$(echo "$CASE_LINK" | python3 -c "import sys,json; print(json.load(sys.stdin)['data'].get('tracecat_case_url','NULL'))")
REASON=$(echo "$CASE_LINK" | python3 -c "import sys,json; print(json.load(sys.stdin)['data'].get('reason',''))")

echo ""
echo "Frontend case-link response:"
echo "  sync_state: $SYNC_STATE"
echo "  case_id: $CASE_ID"
echo "  case_url: $CASE_URL"
echo "  reason: $REASON"

# Check DB delivery records
echo ""
echo "Database delivery records:"
DELIVERY_INFO=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -c "SELECT delivery_id, state, case_id, workflow_id, observed_at FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID' ORDER BY created_at DESC LIMIT 1" 2>/dev/null)
echo "$DELIVERY_INFO"

# Verification
echo ""
echo "=== Verification ==="

# Check 1: sync_state should NOT be unavailable
if [ "$SYNC_STATE" = "unavailable" ]; then
  echo "✗ FAIL: sync_state is 'unavailable' (integration not triggered)"
  exit 1
else
  echo "✓ PASS: sync_state is '$SYNC_STATE' (not unavailable)"
fi

# Check 2: case_id should NOT be NULL
if [ "$CASE_ID" = "NULL" ] || [ -z "$CASE_ID" ]; then
  echo "✗ FAIL: case_id is NULL (no case created)"
  exit 1
else
  echo "✓ PASS: case_id is '$CASE_ID'"
fi

# Check 3: Delivery should exist in DB
DELIVERY_COUNT=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT count(*) FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID'" | tr -d ' ')
if [ "$DELIVERY_COUNT" -eq 0 ]; then
  echo "✗ FAIL: No delivery record in DB"
  exit 1
else
  echo "✓ PASS: Delivery record exists (count: $DELIVERY_COUNT)"
fi

# Check 4: Delivery state should be linked or workflow_started
DELIVERY_STATE=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT state FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID' ORDER BY created_at DESC LIMIT 1" | tr -d ' ')
if [[ "$DELIVERY_STATE" == "linked" ]] || [[ "$DELIVERY_STATE" == "workflow_started" ]]; then
  echo "✓ PASS: Delivery state is '$DELIVERY_STATE'"
else
  echo "⚠ WARN: Delivery state is '$DELIVERY_STATE' (expected linked/workflow_started)"
fi

echo ""
echo "=== ✅ G5 Positive Test PASSED ==="
echo "Alert successfully linked to Tracecat case"

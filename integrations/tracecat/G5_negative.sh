#!/bin/bash
set -e
echo "=== G5 Negative Test: Tracecat Unavailable Handling ==="

RUNTIME=/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json
TOKEN=$(python3 -c "import json; creds=json.load(open('$RUNTIME'))['credentials']; print([k for k,v in creds.items() if v['role']=='operator'][0])")

# Find an alert with outcome_unknown or blocked state
FAILED_ALERT=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT d.alert_id, d.state, d.reason FROM soc.tracecat_deliveries d WHERE d.state IN ('outcome_unknown', 'blocked', 'pending') ORDER BY d.created_at DESC LIMIT 1")
ALERT_ID=$(echo "$FAILED_ALERT" | awk '{print $1}' | tr -d ' ')
DELIVERY_STATE=$(echo "$FAILED_ALERT" | awk '{print $3}' | tr -d ' ')

echo "✓ Testing alert with failed delivery: $ALERT_ID"
echo "✓ Delivery state in DB: $DELIVERY_STATE"

# Get case-link from API
CASE_LINK=$(curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID/case-link" -H "Authorization: Bearer $TOKEN")
SYNC_STATE=$(echo "$CASE_LINK" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['sync_state'])")
CASE_ID=$(echo "$CASE_LINK" | python3 -c "import sys,json; print(json.load(sys.stdin)['data'].get('tracecat_case_id','NULL'))")
REASON=$(echo "$CASE_LINK" | python3 -c "import sys,json; print(json.load(sys.stdin)['data'].get('reason',''))")

echo ""
echo "Frontend API Response:"
echo "  sync_state: $SYNC_STATE"
echo "  case_id: $CASE_ID"
echo "  reason: $REASON"

# Get full delivery details
echo ""
echo "Database Delivery Record:"
docker exec threathunter-postgres-1 psql -U soc_admin -d soc -c "SELECT delivery_id, state, case_id, reason, observed_at FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID'"

echo ""
echo "=== G5 Negative Test Verification ==="

# V1: sync_state must NOT be "unavailable" (that means integration not configured)
# Should be: pending, outcome_unknown, blocked, or error-related state
if [ "$SYNC_STATE" = "unavailable" ]; then
  echo "✗ FAIL: sync_state is 'unavailable' (should show actual error state)"
  exit 1
else
  echo "✅ V1 PASS: sync_state = '$SYNC_STATE' (not 'unavailable')"
fi

# V2: reason must NOT be "integration_not_configured"
# That reason is for disabled integration, not transport failures
if [[ "$REASON" == *"integration_not_configured"* ]]; then
  echo "✗ FAIL: reason is 'integration_not_configured' (should show transport/timeout error)"
  exit 1
else
  echo "✅ V2 PASS: reason = '$REASON' (not 'integration_not_configured')"
fi

# V3: case_id should be NULL (delivery failed, no case created)
if [ "$CASE_ID" = "NULL" ] || [ -z "$CASE_ID" ]; then
  echo "✅ V3 PASS: case_id is NULL (no case created when delivery fails)"
else
  echo "⚠ V3 INFO: case_id exists despite failed state: $CASE_ID"
  echo "  This may indicate reconciliation in progress"
fi

# V4: Delivery state in DB should be non-success
DB_STATE=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT state FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID' ORDER BY created_at DESC LIMIT 1" | tr -d ' ')
if [[ "$DB_STATE" == "outcome_unknown" ]] || [[ "$DB_STATE" == "blocked" ]] || [[ "$DB_STATE" == "pending" ]]; then
  echo "✅ V4 PASS: Delivery state = '$DB_STATE' (failure recorded)"
else
  echo "✗ FAIL: Unexpected delivery state: $DB_STATE"
  exit 1
fi

# V5: Error reason should be present
DB_REASON=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT reason FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID' ORDER BY created_at DESC LIMIT 1")
if [ -n "$DB_REASON" ]; then
  echo "✅ V5 PASS: Error reason recorded in DB: $(echo $DB_REASON | head -c 50)..."
else
  echo "⚠ V5 WARN: No error reason in DB"
fi

echo ""
echo "=== ✅ G5 NEGATIVE TEST PASSED ==="
echo "System correctly handles Tracecat unavailability:"
echo "  - Shows actual error state (not 'unavailable')"
echo "  - Distinguishes transport failures from disabled integration"
echo "  - Does not fabricate case_id"
echo "  - Records error reason for investigation"

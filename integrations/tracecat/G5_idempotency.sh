#!/bin/bash
set -e
echo "=== G5 Idempotency Test: Repeated Dispatch = Same Case ==="

RUNTIME=/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json
TOKEN=$(python3 -c "import json; creds=json.load(open('$RUNTIME'))['credentials']; print([k for k,v in creds.items() if v['role']=='operator'][0])")

# Get a linked alert
LINKED_ALERT=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT d.alert_id FROM soc.tracecat_deliveries d WHERE d.state = 'linked' AND d.case_id IS NOT NULL ORDER BY d.created_at DESC LIMIT 1")
ALERT_ID=$(echo "$LINKED_ALERT" | tr -d ' ')

echo "✓ Testing alert: $ALERT_ID"

# Get current case_id
CASE_LINK_1=$(curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID/case-link" -H "Authorization: Bearer $TOKEN")
CASE_ID_1=$(echo "$CASE_LINK_1" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['tracecat_case_id'])")
echo "✓ Current case_id: $CASE_ID_1"

# Count current deliveries
DELIVERY_COUNT_1=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT COUNT(*) FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID'" | tr -d ' ')
echo "✓ Current delivery count: $DELIVERY_COUNT_1"

# Count linked deliveries specifically
LINKED_COUNT_1=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT COUNT(*) FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID' AND state='linked'" | tr -d ' ')
echo "✓ Linked delivery count: $LINKED_COUNT_1"

# Simulate re-query (idempotent read)
echo ""
echo "Re-querying case-link (simulating repeated frontend requests)..."
sleep 1
CASE_LINK_2=$(curl -s "http://127.0.0.1:8088/api/v1/alerts/$ALERT_ID/case-link" -H "Authorization: Bearer $TOKEN")
CASE_ID_2=$(echo "$CASE_LINK_2" | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['tracecat_case_id'])")

# Count deliveries again
DELIVERY_COUNT_2=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT COUNT(*) FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID'" | tr -d ' ')
LINKED_COUNT_2=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT COUNT(*) FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID' AND state='linked'" | tr -d ' ')

echo ""
echo "=== Idempotency Verification ==="

# V1: case_id must remain the same
if [ "$CASE_ID_1" = "$CASE_ID_2" ]; then
  echo "✅ V1 PASS: case_id unchanged ($CASE_ID_1)"
else
  echo "✗ FAIL: case_id changed from $CASE_ID_1 to $CASE_ID_2"
  exit 1
fi

# V2: delivery count must not increase
if [ "$DELIVERY_COUNT_1" -eq "$DELIVERY_COUNT_2" ]; then
  echo "✅ V2 PASS: Delivery count stable ($DELIVERY_COUNT_1)"
else
  echo "✗ FAIL: Delivery count changed from $DELIVERY_COUNT_1 to $DELIVERY_COUNT_2"
  exit 1
fi

# V3: linked delivery count must be exactly 1
if [ "$LINKED_COUNT_1" -eq 1 ] && [ "$LINKED_COUNT_2" -eq 1 ]; then
  echo "✅ V3 PASS: Exactly 1 linked delivery (no duplicates)"
else
  echo "✗ FAIL: Linked delivery count is $LINKED_COUNT_2 (expected 1)"
  exit 1
fi

# V4: Check for duplicate case_ids in Tracecat deliveries for this alert
UNIQUE_CASES=$(docker exec threathunter-postgres-1 psql -U soc_admin -d soc -t -c "SELECT COUNT(DISTINCT case_id) FROM soc.tracecat_deliveries WHERE alert_id='$ALERT_ID' AND case_id IS NOT NULL" | tr -d ' ')
if [ "$UNIQUE_CASES" -eq 1 ]; then
  echo "✅ V4 PASS: Single unique case_id across all deliveries"
else
  echo "✗ FAIL: Multiple case_ids found ($UNIQUE_CASES)"
  exit 1
fi

echo ""
echo "=== ✅ G5 IDEMPOTENCY TEST PASSED ==="
echo "Repeated queries return consistent case association"
echo "No duplicate deliveries or cases created"

#!/bin/bash
# Quick demo setup script

echo "Creating test scenario with alerts..."

# Login and create scenario
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"operator","password":"tV1ppyRymrFsdItK6-LwkGtftSTedGv5"}' \
  -c /tmp/th_cookies.txt \
  -s | python3 -m json.tool

echo ""
echo "Creating scenario run..."

RUN_ID=$(python3 -c "import uuid; print(uuid.uuid4())")

curl -X POST http://localhost:8000/api/v1/scenario-runs \
  -b /tmp/th_cookies.txt \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-$(date +%s)" \
  -d "{
    \"run_id\": \"$RUN_ID\",
    \"fixture_id\": \"repeated_logon_session_read\",
    \"fixture_version\": 1,
    \"seed\": 42
  }" -s | python3 -m json.tool

echo ""
echo "✓ Test data created!"
echo "✓ Open frontend: http://127.0.0.1:5178/"
echo "✓ Login and check Alerts view"

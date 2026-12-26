# ThreatHunter ↔ Tracecat Integration Demo Guide

## Quick Start - Running Services

All services should be running:
- ✅ **Frontend:** http://127.0.0.1:5178/
- ✅ **Backend:** http://localhost:8000
- ✅ **Tracecat:** http://localhost:8089
- ✅ **PostgreSQL:** port 55432

## End-to-End Demo Flow

### Step 1: Generate Test Data

First, create a scenario run with test alerts:

```bash
# From the threathunter directory
cd /Users/alanyoung/Orico/code/capco/threathunter

# Login to get credentials
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"operator","password":"tV1ppyRymrFsdItK6-LwkGtftSTedGv5"}' \
  -c cookies.txt

# Create a scenario run
curl -X POST http://localhost:8000/api/v1/scenario-runs \
  -b cookies.txt \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: demo-$(date +%s)" \
  -d '{
    "run_id": "00000000-0000-0000-0000-000000000001",
    "fixture_id": "repeated_logon_session_read",
    "fixture_version": 1,
    "seed": 42
  }'
```

This creates alerts in the `sandbox-app` source.

### Step 2: View Alerts in Frontend

1. Open http://127.0.0.1:5178/ in your browser
2. Login with:
   - Username: `operator`
   - Password: `tV1ppyRymrFsdItK6-LwkGtftSTedGv5`
3. Navigate to **Alerts** view
4. You should see test alerts from the scenario

### Step 3: Trigger Case Creation

Currently, the frontend doesn't have a "Create Case" button yet. We'll trigger it via the backend API:

```bash
# Get an alert ID from the frontend or via API
ALERT_ID="<copy-alert-id-from-frontend>"

# Manually create a delivery and dispatch to Tracecat
# This simulates what the frontend "Create Case" button would do
```

**Note:** The backend needs Tracecat client integration to dispatch workflows. Let me check if that's implemented...

### Step 4: Monitor Workflow Execution

1. Open Tracecat UI: http://localhost:8089
2. Navigate to the workflow: **ThreatHunter Case Ensure Test**
3. Check **Runs** tab for recent executions
4. You should see the workflow execution with:
   - Trigger data (delivery_id, operation, external_key)
   - Claim delivery action (calling backend)
   - Status and results

### Step 5: View Case Link in Frontend

Once the workflow completes:
1. Return to the alert in ThreatHunter frontend
2. The alert should show a **Case Link** to Tracecat
3. Status shows the case creation result

---

## Current Integration Status

### ✅ Working Components

1. **Webhook Trigger:** Tracecat webhook accepts authenticated requests
2. **Workflow Execution:** Workflow reads trigger data and constructs proper requests
3. **Backend Callbacks:** Workflow successfully calls backend integration endpoints
4. **Authentication:** Both directions use correct auth (webhook API key, bridge token)

### ⚠️ Missing for Full Demo

1. **Backend Dispatch Client:** Code to dispatch workflows from backend isn't active yet
2. **Frontend UI:** "Create Case" button not implemented
3. **Delivery Record Management:** Need to create delivery records before dispatch

### 🔧 Quick Manual Test (Current Working Flow)

You can test the working integration right now:

```bash
# Test script with proper authentication
cd /Users/alanyoung/Orico/code/capco/threathunter/integrations/tracecat
python3 test_x_tracecat_key.py
```

This:
1. ✅ Sends webhook to Tracecat with test data
2. ✅ Triggers workflow execution
3. ✅ Workflow calls backend /claim endpoint
4. ⚠️ Backend returns 503 (expected - no delivery record exists)

## Configuration Reference

### Tracecat Workflow
- **ID:** wf_0N4VMCmim21y45OyVvlcar
- **Webhook URL:** http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305
- **API Key (incoming):** tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p
- **Secret (bridge_token):** RHQmKKekmAmEr0ebRBQMqkVPB1UE_jlc5aP9m5ZMf7OvGXUA680HCotn1TyLgROQ

### Webhook Authentication
Incoming webhooks must include header:
```
x-tracecat-api-key: tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p
```

### Backend Integration Endpoints
- POST `/internal/v1/tracecat/deliveries/{delivery_id}/claim`
- POST `/internal/v1/tracecat/deliveries/{delivery_id}/create-permit`
- POST `/internal/v1/tracecat/receipts`

All require:
```
Authorization: Bearer RHQmKKekmAmEr0ebRBQMqkVPB1UE_jlc5aP9m5ZMf7OvGXUA680HCotn1TyLgROQ
```

## Next Steps to Complete Demo

1. **Implement Backend Dispatch Client** - Use TracecatWebhookClient to dispatch workflows
2. **Add Delivery Record Creation** - Create records in `soc.tracecat_deliveries` before dispatch
3. **Frontend "Create Case" Button** - Trigger backend API to initiate case creation
4. **Case Link Display** - Show Tracecat case links in alert details

## Troubleshooting

### Workflow Returns 503
**Expected** - means delivery record doesn't exist in database. For testing without full flow, this proves integration works.

### Workflow Variables Show as None
Check workflow version is **published** (not just current/draft). Expressions only work in published versions.

### Authentication Fails
- Incoming webhook: Requires `x-tracecat-api-key` header
- Backend callbacks: Requires `Authorization: Bearer {bridge_token}`
- Both tokens must match configuration

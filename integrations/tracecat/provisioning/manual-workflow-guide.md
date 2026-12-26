# Tracecat Workflow Manual Provisioning Guide

**Target Environment:** Tracecat 1.6.0 Community Edition at http://127.0.0.1:8089  
**Workspace:** Default Workspace (`53bf9c81-6286-4dbc-8b88-d62a71d15285`)  
**User:** operator@capco.com (superuser)  
**Purpose:** Capco ThreatHunter Phase 1 G0 integration workflows

---

## Prerequisites

### 1. Verify Login
- Navigate to http://127.0.0.1:8089
- Login with `operator@capco.com` and provided password
- Confirm you see "Default Workspace" in the UI

### 2. Configure Bridge Credential
Before creating workflows, configure the scoped bridge bearer token:

1. Navigate to **Credentials** in Tracecat UI (under Configure section)
2. Click **Create credential**
3. Create new credential:
   - **Name:** `threathunter_bridge_token`
   - **Description:** "ThreatHunter bridge API bearer token"
   - **Environment:** `default`
   - **Type:** Key-value pair
   - **Keys:** Add one entry:
     - **Key:** `token`
     - **Value:** Generate a random 32+ character string (e.g., using `openssl rand -base64 32`)
4. Click **Create credential**
5. **IMPORTANT:** Store the same token value in `/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json`:
   ```json
   {
     "bridge_token": "<your-generated-token>"
   }
   ```
   Set file permissions: `chmod 600 backend/.runtime.json`

### 3. Configure Webhook Authentication Keys
For each workflow, you'll need webhook authentication. Create two more credentials:

**Credential 2:**
- **Name:** `webhook_key_ensure`
- **Description:** "Webhook auth for case ensure workflow"
- **Keys:** Key=`token`, Value=generate using `openssl rand -hex 32`

**Credential 3:**
- **Name:** `webhook_key_refresh`
- **Description:** "Webhook auth for case refresh workflow"
- **Keys:** Key=`token`, Value=generate using `openssl rand -hex 32`

Note: `webhook_key_reconcile` is not needed as reconcile uses scheduled trigger

---

## Workflow 1: th.case.ensure.v1

### Purpose
Create or find a Tracecat case based on ThreatHunter alert delivery; authenticate and callback with result.

### Step-by-Step Creation

#### 1.1 Create New Workflow
- Click **"Create Workflow"** button
- **Title:** `th.case.ensure.v1`
- **Description:** `ThreatHunter case ensure: create if not exists, callback with result`
- **Entrypoint Type:** Webhook
- Click **Create**

#### 1.2 Configure Webhook Trigger
The workflow automatically creates a webhook trigger node. Configure it:
- **Webhook Path:** Note the generated webhook URL: `http://127.0.0.1:8089/api/webhooks/{workflow_id}/{secret}`
- **Authentication:**
  - Method: API Key Header
  - Header name: `x-tracecat-api-key`
  - Secret: Select the credential `webhook_key_ensure` (created in Prerequisites)
- **HTTP Method:** POST only
- **Payload Schema:** (optional, for validation)
  ```json
  {
    "contract_version": "1.0",
    "operation": "ensure",
    "delivery_id": "uuid",
    "message_id": "uuid",
    "alert_id": "uuid",
    "external_key": "string",
    "callback_capability": "string",
    "summary": "string",
    "priority": "low|medium|high|critical"
  }
  ```

#### 1.3 Add Action: Claim Delivery
- Click **"+"** to add action after webhook trigger
- **Action Type:** `core.http.request`
- **Title:** `Claim Delivery`
- **Configuration:**
  - **Method:** POST
  - **URL:** `http://host.docker.internal:8000/internal/v1/tracecat/deliveries/{{ TRIGGER.delivery_id }}/claim`
    - ⚠️ **Note:** Replace `host.docker.internal` with actual bridge endpoint. For Docker on Mac, `host.docker.internal` routes to host. For Linux, use SOC backend container name or IP.
  - **Headers:**
    ```json
    {
      "Authorization": "Bearer ${{ SECRETS.threathunter_bridge_token.token }}",
      "Content-Type": "application/json"
    }
    ```
  - **Body:**
    ```json
    {
      "attempt_id": "{{ FN.uuid() }}",
      "operation": "{{ TRIGGER.operation }}",
      "external_key": "{{ TRIGGER.external_key }}",
      "workflow_id": "{{ WORKFLOW.id }}",
      "workflow_revision": "{{ WORKFLOW.version }}"
    }
    ```
  - **Follow Redirects:** false
  - **Timeout:** 15 seconds

#### 1.4 Add Conditional: Check Claim Success
- Add action: `core.transform.conditional`
- **Title:** `Check Claim State`
- **Condition:** `{{ ACTIONS.claim_delivery.data.state == "claimed" }}`
- **If False:** Terminate workflow with error

#### 1.5 Add Action: List Existing Cases
- **Action Type:** `core.cases.list_cases`
- **Title:** `Search Existing Cases`
- **Configuration:**
  - **Workspace ID:** `53bf9c81-6286-4dbc-8b88-d62a71d15285`
  - **Payload Filter:**
    ```json
    {
      "external_key": "{{ TRIGGER.external_key }}"
    }
    ```
  - **Limit:** 2
  - **Include Payload:** true

#### 1.6 Add Conditional: Check Case Count
- **Title:** `Check Case Count`
- **Condition:** `{{ ACTIONS.search_existing_cases.items | length }}`
- Branch logic:
  - **0 matches:** Continue to create case
  - **1 match:** Skip to get case
  - **>1 matches:** Terminate with error "multiple_matches"

#### 1.7 Add Action: Request Create Permit (if 0 matches)
- **Action Type:** `core.http.request`
- **Title:** `Request Create Permit`
- **Configuration:**
  - **Method:** POST
  - **URL:** `http://host.docker.internal:8000/internal/v1/tracecat/deliveries/{{ TRIGGER.delivery_id }}/create-permit`
  - **Headers:**
    ```json
    {
      "Authorization": "Bearer ${{ SECRETS.threathunter_bridge_token.token }}",
      "Content-Type": "application/json"
    }
    ```
  - **Body:**
    ```json
    {
      "attempt_id": "{{ ACTIONS.claim_delivery.data.attempt_id }}",
      "external_key": "{{ TRIGGER.external_key }}",
      "lookup_complete": true,
      "matches": []
    }
    ```

#### 1.8 Add Conditional: Check Permit
- **Condition:** `{{ ACTIONS.request_create_permit.data.permit_id != null }}`
- **If False:** Terminate with error

#### 1.9 Add Action: Create Case (if permit granted)
- **Action Type:** `core.cases.create_case`
- **Title:** `Create Tracecat Case`
- **Configuration:**
  - **Summary:** `{{ TRIGGER.summary }}`
  - **Description:** `[SYNTHETIC] ThreatHunter alert requires investigation`
  - **Priority:** `{{ TRIGGER.priority }}`
  - **Severity:** `medium`
  - **Status:** `new`
  - **Payload:**
    ```json
    {
      "contract_version": "1.0",
      "external_key": "{{ TRIGGER.external_key }}",
      "alert_id": "{{ TRIGGER.alert_id }}",
      "scenario_id": "{{ TRIGGER.scenario_id }}",
      "run_id": "{{ TRIGGER.run_id }}",
      "provenance_kind": "{{ TRIGGER.provenance_kind }}"
    }
    ```
- ⚠️ **CRITICAL:** In action settings, **disable retry** for this action. Set retry attempts to 0.

#### 1.10 Add Action: Get Case
- **Action Type:** `core.cases.get_case`
- **Title:** `Get Case Details`
- **Configuration:**
  - **Case ID:** Use conditional expression:
    ```
    {{ ACTIONS.create_tracecat_case.id if ACTIONS.create_tracecat_case else ACTIONS.search_existing_cases.items[0].id }}
    ```

#### 1.11 Add Action: Send Receipt Callback
- **Action Type:** `core.http.request`
- **Title:** `Send Receipt to Bridge`
- **Configuration:**
  - **Method:** POST
  - **URL:** `http://host.docker.internal:8000/internal/v1/tracecat/receipts`
  - **Headers:**
    ```json
    {
      "Authorization": "Bearer ${{ SECRETS.threathunter_bridge_token.token }}",
      "x-tracecat-callback-capability": "{{ TRIGGER.callback_capability }}",
      "Content-Type": "application/json"
    }
    ```
  - **Body:**
    ```json
    {
      "contract_version": "1.0",
      "receipt_id": "{{ FN.uuid() }}",
      "delivery_id": "{{ TRIGGER.delivery_id }}",
      "attempt_id": "{{ ACTIONS.claim_delivery.data.attempt_id }}",
      "message_id": "{{ TRIGGER.message_id }}",
      "external_key": "{{ TRIGGER.external_key }}",
      "operation": "ensure",
      "result": "{{ 'created' if ACTIONS.create_tracecat_case else 'found' }}",
      "workflow_id": "{{ WORKFLOW.id }}",
      "workflow_revision": "{{ WORKFLOW.version }}",
      "workflow_execution_id": "{{ WORKFLOW.execution_id }}",
      "case": "{{ ACTIONS.get_case_details }}",
      "observed_at": "{{ FN.now() }}",
      "error_code": null
    }
    ```

#### 1.12 Publish Workflow
- Click **"Publish"** button
- Confirm workflow is in **"Online"** status
- Note the webhook URL and workflow ID

---

## Workflow 2: th.case.reconcile.v1

### Purpose
Periodically reconcile ThreatHunter deliveries with existing Tracecat cases by external marker.

### Step-by-Step Creation

#### 2.1 Create New Workflow
- **Title:** `th.case.reconcile.v1`
- **Description:** `ThreatHunter case reconciliation: match by external marker`
- **Entrypoint Type:** Schedule

#### 2.2 Configure Schedule Trigger
- **Schedule Type:** Cron
- **Cron Expression:** `0 */6 * * *` (every 6 hours)
- **Timezone:** UTC

#### 2.3 Add Action: List Pending Deliveries
- **Action Type:** `core.http.request`
- **Title:** `List Pending Deliveries`
- **Configuration:**
  - **Method:** GET
  - **URL:** `http://host.docker.internal:8000/internal/v1/tracecat/deliveries?operation=reconcile&limit=10`
  - **Headers:**
    ```json
    {
      "Authorization": "Bearer {{ SECRETS.threathunter_bridge_token }}"
    }
    ```

#### 2.4 Add Loop: For Each Delivery
- **Action Type:** `core.transform.for_each`
- **Items:** `{{ ACTIONS.list_pending_deliveries.data.items }}`

#### 2.5 Inside Loop: List Cases by External Key
- **Action Type:** `core.cases.list_cases`
- **Title:** `Search Cases by Marker`
- **Configuration:**
  - **Workspace ID:** `53bf9c81-6286-4dbc-8b88-d62a71d15285`
  - **Payload Filter:**
    ```json
    {
      "external_key": "{{ LOOP_ITEM.external_key }}"
    }
    ```
  - **Limit:** 2
  - **Include Payload:** true

#### 2.6 Inside Loop: Send Reconciliation Result
- **Action Type:** `core.http.request`
- **Title:** `Send Reconciliation Receipt`
- **Configuration:**
  - **Method:** POST
  - **URL:** `http://host.docker.internal:8000/internal/v1/tracecat/receipts`
  - **Headers:**
    ```json
    {
      "Authorization": "Bearer ${{ SECRETS.threathunter_bridge_token.token }}",
      "x-tracecat-callback-capability": "{{ LOOP_ITEM.callback_capability }}",
      "Content-Type": "application/json"
    }
    ```
  - **Body:**
    ```json
    {
      "contract_version": "1.0",
      "receipt_id": "{{ FN.uuid() }}",
      "delivery_id": "{{ LOOP_ITEM.delivery_id }}",
      "attempt_id": "{{ LOOP_ITEM.attempt_id }}",
      "message_id": "{{ LOOP_ITEM.message_id }}",
      "external_key": "{{ LOOP_ITEM.external_key }}",
      "operation": "reconcile",
      "result": "{{ 'found' if (ACTIONS.search_cases_by_marker.items | length) == 1 else ('conflict' if (ACTIONS.search_cases_by_marker.items | length) > 1 else 'not_found') }}",
      "workflow_id": "{{ WORKFLOW.id }}",
      "workflow_revision": "{{ WORKFLOW.version }}",
      "workflow_execution_id": "{{ WORKFLOW.execution_id }}",
      "case": "{{ ACTIONS.search_cases_by_marker.items[0] if (ACTIONS.search_cases_by_marker.items | length) == 1 else null }}",
      "observed_at": "{{ FN.now() }}",
      "error_code": null
    }
    ```

#### 2.7 Publish Workflow
- Click **"Publish"**
- Schedule will activate automatically

---

## Workflow 3: th.case.refresh.v1

### Purpose
Update ThreatHunter with current Tracecat case state via webhook trigger.

### Step-by-Step Creation

#### 3.1 Create New Workflow
- **Title:** `th.case.refresh.v1`
- **Description:** `ThreatHunter case refresh: callback with current state`
- **Entrypoint Type:** Webhook

#### 3.2 Configure Webhook Trigger
- **Authentication:** API Key Header `x-tracecat-api-key` with credential `webhook_key_refresh` (created in Prerequisites)
- **HTTP Method:** POST
- **Payload Schema:**
  ```json
  {
    "contract_version": "1.0",
    "operation": "refresh",
    "delivery_id": "uuid",
    "case_id": "string",
    "callback_capability": "string"
  }
  ```

#### 3.3 Add Action: Get Case
- **Action Type:** `core.cases.get_case`
- **Title:** `Get Current Case State`
- **Configuration:**
  - **Case ID:** `{{ TRIGGER.case_id }}`

#### 3.4 Add Action: Send Refresh Callback
- **Action Type:** `core.http.request`
- **Title:** `Send Refresh Receipt`
- **Configuration:**
  - **Method:** POST
  - **URL:** `http://host.docker.internal:8000/internal/v1/tracecat/receipts`
  - **Headers:**
    ```json
    {
      "Authorization": "Bearer ${{ SECRETS.threathunter_bridge_token.token }}",
      "x-tracecat-callback-capability": "{{ TRIGGER.callback_capability }}",
      "Content-Type": "application/json"
    }
    ```
  - **Body:**
    ```json
    {
      "contract_version": "1.0",
      "receipt_id": "{{ FN.uuid() }}",
      "delivery_id": "{{ TRIGGER.delivery_id }}",
      "attempt_id": "{{ TRIGGER.attempt_id }}",
      "message_id": "{{ TRIGGER.message_id }}",
      "external_key": "{{ ACTIONS.get_current_case_state.payload.external_key }}",
      "operation": "refresh",
      "result": "refreshed",
      "workflow_id": "{{ WORKFLOW.id }}",
      "workflow_revision": "{{ WORKFLOW.version }}",
      "workflow_execution_id": "{{ WORKFLOW.execution_id }}",
      "case": "{{ ACTIONS.get_current_case_state }}",
      "observed_at": "{{ FN.now() }}",
      "error_code": null
    }
    ```

#### 3.5 Publish Workflow
- Click **"Publish"**

---

## Post-Creation Verification

### 1. Record Workflow IDs
After creating all three workflows, record their IDs:
- Navigate to each workflow
- Copy workflow ID from URL or workflow settings
- Update `integrations/tracecat/provisioning/g0-status.json` with:
  ```json
  {
    "workflows_created": [
      {"name": "th.case.ensure.v1", "id": "<workflow_id>", "webhook_url": "<full_url>"},
      {"name": "th.case.reconcile.v1", "id": "<workflow_id>", "schedule": "0 */6 * * *"},
      {"name": "th.case.refresh.v1", "id": "<workflow_id>", "webhook_url": "<full_url>"}
    ]
  }
  ```

### 2. Configure SOC Backend Integration
In `/Users/alanyoung/Orico/code/capco/threathunter/backend/.runtime.json`, configure:
```json
{
  "bridge_token": "<your-generated-token>",
  "tracecat_ensure_workflow": {
    "webhook_url": "http://127.0.0.1:8089/api/webhooks/<workflow_id>/<webhook_secret>",
    "webhook_key": "<your-webhook-key-ensure>",
    "operation": "ensure",
    "workflow_id": "<workflow_id>",
    "workflow_revision": "1",
    "enabled": true
  }
}
```

### 3. Test th.case.ensure.v1
Execute from SOC backend:
```bash
# From threathunter backend directory
python3 -c "
from app.integrations.tracecat import TracecatWebhookClient, TracecatConfig
import json

config = TracecatConfig(
    webhook_url='http://127.0.0.1:8089/api/webhooks/<workflow_id>/<secret>',
    webhook_key='<your-webhook-key-ensure>',
    operation='ensure',
    workflow_id='<workflow_id>',
    workflow_revision='1',
    enabled=True
)

client = TracecatWebhookClient(config)

payload = {
    'contract_version': '1.0',
    'operation': 'ensure',
    'delivery_id': '11111111-1111-1111-1111-111111111111',
    'message_id': '22222222-2222-2222-2222-222222222222',
    'alert_id': '33333333-3333-3333-3333-333333333333',
    'external_key': 'TEST-ALERT-001',
    'callback_capability': 'test-capability-123',
    'summary': '[SYNTHETIC] Test alert for G0 verification',
    'priority': 'medium',
    'scenario_id': 'test-scenario',
    'run_id': 'test-run-001',
    'provenance_kind': 'synthetic_replay'
}

result = client.send(payload)
print(json.dumps({'state': result.state, 'execution_id': result.workflow_execution_id}, indent=2))
"
```

Expected result:
- `state`: `workflow_started`
- `workflow_execution_id`: non-null UUID

### 4. Verify in Tracecat UI
1. Navigate to **Workflows** → **th.case.ensure.v1**
2. Click **"Executions"** tab
3. Find your test execution
4. Verify all actions completed successfully
5. Navigate to **Cases** → verify new case created with:
   - Summary: "[SYNTHETIC] Test alert for G0 verification"
   - Payload contains `external_key: "TEST-ALERT-001"`

### 5. Verify Bridge Received Receipt
Check SOC backend logs for receipt from callback:
```bash
# Check backend logs for receipt
docker logs threathunter-soc-backend 2>&1 | grep "receipt" | tail -20
```

Expected: Receipt with `result: "created"`, matching case ID

---

## Troubleshooting

### Workflow Execution Failed
1. Check workflow execution logs in Tracecat UI
2. Verify bridge endpoint URL is reachable from Tracecat containers:
   ```bash
   docker exec threathunter-tracecat-api curl -v http://host.docker.internal:8000/internal/v1/tracecat/health
   ```
3. Verify bearer token matches between Tracecat secret and backend `.runtime.json`

### Case Not Created
1. Check `create_case` action logs for errors
2. Verify workspace ID is correct
3. Confirm create permit was issued (check bridge logs)

### Callback Failed
1. Verify `x-tracecat-callback-capability` header is present
2. Check bridge logs for capability validation errors
3. Confirm delivery exists in SOC database

### Authentication Errors
1. Verify webhook key in Tracecat secret matches key used in trigger
2. Confirm bearer token is correctly configured
3. Check HTTP status codes in action execution logs

---

## Security Reminders

- **Never** expose `callback_capability` in case payloads, exports, or logs
- **Never** log bearer tokens or webhook keys
- Review workflow execution history periodically and redact sensitive fields
- Rotate webhook keys and bearer tokens regularly
- Restrict callback gateway to /32 IP ranges only

---

## Next Steps After Manual Creation

1. Update `integrations/tracecat/provisioning/g0-status.json` with actual workflow IDs and test results
2. Execute negative tests (wrong webhook key, unauthorized callback, duplicate dispatch)
3. Configure callback gateway with /32 IP restriction
4. Run full G0 test suite
5. Document actual execution evidence with screenshots (redact secrets)
6. Mark G0/G5 as PASSED or document remaining blockers

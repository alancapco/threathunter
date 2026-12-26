# G5 Case Sync — Frozen Interface Specification

**Status:** Implementation contract freeze for immediate engineering fanout  
**Authority:** System architect via team-lead approval  
**Issued:** 2026-12-20  
**Version:** 1.1 (2026-12-21, team-lead amendments — see Section 10)  
**Scope:** Case-ensure/refresh POST routes, extended case-link GET, state machine, receipt models and implementation checklist for backend/frontend/platform recovery

**CRITICAL:** This specification is frozen. No field name, state transition, or security boundary may be changed without explicit team-lead written approval and version increment. Implementation must reject unknown fields and enforce exact semantics.

---

## 1. POST /api/v1/alerts/{alert_id}/case-ensure

### 1.1 Purpose
Create delivery job ensuring one Tracecat case exists for the alert. Idempotent; never creates duplicate cases on retry with same key.

### 1.2 Authorization & Security
- Requires authenticated session with read scope on alert's source
- CSRF protection mandatory (validate CSRF token from session)
- Idempotency-Key header required (UUID format, scoped by caller+route+alert_id)
- Same key + same alert = return existing job reference
- Same key + different alert = 409 IDEMPOTENCY_CONFLICT

### 1.3 Request
```
POST /api/v1/alerts/{alert_id}/case-ensure
Headers:
  Cookie: session=...
  X-CSRF-Token: <from session>
  Idempotency-Key: <client UUID>
Body: {}
```

Alert must exist and belong to authorized source. No request body.

### 1.4 Response — 202 Accepted
```json
{
  "request_id": "uuid",
  "data": {
    "job_id": "uuid",
    "delivery_id": "uuid", 
    "alert_id": "uuid",
    "sync_state": "pending" | "workflow_started" | "awaiting_receipt" | "linked" | "outcome_unknown" | "reconciling" | "conflict" | "blocked",
    "created_at": "2026-12-20T10:00:00Z",
    "operation": "ensure"
  }
}
```

**sync_state semantics:**
- `pending`: delivery row created, not dispatched yet
- `workflow_started`: webhook POST succeeded, wf_exec_id recorded
- `awaiting_receipt`: started, receipt not yet received
- `linked`: receipt confirmed, case_id mapped
- `outcome_unknown`: ambiguous result (timeout/lost callback after potential create)
- `reconciling`: read-only reconciliation in progress
- `conflict`: >1 upstream case with exact marker found
- `blocked`: cannot proceed (zero matches after uncertain create, manual resolution required)

### 1.5 Error Responses
- 401: unauthenticated
- 403: source not authorized or CSRF failure
- 404: alert not found
- 409: idempotency conflict (same key, different alert) or VERSION_CONFLICT
- 422: invalid alert_id format
- 503: Tracecat integration unavailable

### 1.6 State Machine Enforcement
**Existing delivery for this alert:**
- If state is `pending` or `workflow_started` or `awaiting_receipt`: return existing job reference (202)
- If state is `linked`: return existing job reference with final case mapping (202)
- If state is `outcome_unknown` or `reconciling`: return existing reference, **never create new delivery** (202)
- If state is `conflict` or `blocked`: return existing reference with error detail; operator must resolve before retry (202)

**No blind retry after outcome_unknown.** Only read-only reconciliation or manual confirmed-no-effect recovery.

---

## 2. POST /api/v1/alerts/{alert_id}/case-refresh

### 2.1 Purpose
Refresh projection from known linked case. Requires prior successful case-ensure (linked state).

### 2.2 Authorization & Security
Same as case-ensure: authenticated session, source scope, CSRF, Idempotency-Key.

### 2.3 Request
```
POST /api/v1/alerts/{alert_id}/case-refresh
Headers: (same as ensure)
Body: {}
```

### 2.4 Response — 202 Accepted
```json
{
  "request_id": "uuid",
  "data": {
    "job_id": "uuid",
    "delivery_id": "uuid",
    "alert_id": "uuid", 
    "sync_state": "workflow_started" | "awaiting_receipt" | "linked",
    "created_at": "2026-12-20T10:05:00Z",
    "operation": "refresh"
  }
}
```

### 2.5 Error Responses
- Same as ensure, plus:
- 409: `MAPPING_NOT_FOUND` — no linked case exists, run case-ensure first
- 409: `RECONCILIATION_REQUIRED` — uncertain prior state, run read-only reconciliation first

### 2.6 Preconditions
- Alert must have `delivery.sync_state = 'linked'` and known `case_id`
- If state is `outcome_unknown`, `reconciling`, `conflict`, or `blocked`: reject with 409 and require resolution

---

## 3. GET /api/v1/alerts/{alert_id}/case-link

### 3.1 Extended Response Schema
```json
{
  "request_id": "uuid",
  "data": {
    "alert_id": "uuid",
    "sync_state": "pending" | "workflow_started" | "awaiting_receipt" | "linked" | "outcome_unknown" | "reconciling" | "conflict" | "blocked" | null,
    "tracecat_case_id": "string | null",
    "tracecat_case_short_id": "string | null", 
    "tracecat_case_url": "https://... | null",
    "projection": {
      "status": "open" | "closed" | "investigating" | null,
      "priority": "unknown" | "low" | "medium" | "high" | "critical" | null,
      "severity": "unknown" | "informational" | "low" | "medium" | "high" | "critical" | "fatal" | null,
      "verdict": "unknown" | "benign" | "suspicious" | "malicious" | null,
      "assignee_id": "uuid | null",
      "updated_at": "2026-12-20T10:10:00Z | null"
    },
    "observed_at": "2026-12-20T10:10:00Z | null",
    "stale": true | false,
    "delivery_id": "uuid | null",
    "workflow_id": "string | null",
    "workflow_revision": "string | null",
    "workflow_execution_id": "string | null",
    "last_attempt_at": "2026-12-20T10:00:00Z | null",
    "attempts": 3,
    "can_retry": true | false,
    "error_code": "AUTH_FAILED" | "TIMEOUT" | "CONFLICT" | "UNKNOWN" | null,
    "error_detail": "string | null"
  }
}
```

### 3.2 Field Semantics
- `sync_state`: null if no delivery ever attempted
- `tracecat_case_id`: upstream case ID, null if not linked
- `tracecat_case_url`: verified safe URL from G0 manual provisioning config, null if unavailable
- `projection`: cached upstream fields, null if never received
- `observed_at`: when projection was last updated
- `stale`: true if `now - observed_at > 60s` and case was open (refresh recommended)
- `delivery_id`: current/latest delivery UUID
- `workflow_id`, `workflow_revision`: pinned workflow identity from delivery
- `workflow_execution_id`: upstream execution ID if workflow started
- `attempts`: dispatch attempt count for current delivery
- `can_retry`: false if state is `blocked`, `conflict`, or max attempts exceeded
- `error_code`, `error_detail`: safe error info (no secrets/tokens)

### 3.3 Authorization
Same scope as alert read. No cross-source leakage.

---

## 4. Repository Method: prepare_dispatch

### 4.1 Signature (backend/app/repository.py extension)
```python
class Repository:
    def prepare_dispatch(self, conn, alert_id: UUID, operation: Literal['ensure','refresh']) -> dict:
        """
        Atomically prepare delivery for dispatch. Returns workflow identity, 
        message/delivery/attempt IDs and authorization state.
        
        MUST be called within active transaction (conn).
        Caller dispatches webhook POST outside transaction.
        
        Returns:
        {
          'delivery_id': UUID,
          'message_id': UUID,
          'attempt_id': UUID,
          'external_key': str,  # stable alert integration key
          'workflow_id': str,   # from alert source config
          'workflow_revision': str,
          'webhook_url': str,   # redacted in logs
          'callback_capability': str,  # random secret for this delivery
          'operation': 'ensure' | 'refresh',
          'alert': {...},  # summary, rule, evidence_refs, scenario_id, run_id
          'prior_case_id': str | None,  # for refresh, None for ensure
          'can_create': bool,  # false if outcome_unknown/reconciling
          'sync_state': str
        }
        
        Raises:
          KeyError if alert not found
          PermissionError if source not configured for Tracecat
          ValueError if precondition violated (e.g., refresh without linked case)
        """
```

### 4.2 Implementation Requirements
1. Lock delivery row: `SELECT ... FOR UPDATE` or `pg_advisory_xact_lock` on (alert_id, operation)
2. Check existing delivery state; enforce state machine (section 1.6)
3. For `ensure`: check if create authorization already issued; if `outcome_unknown`, set `can_create=False`
4. For `refresh`: require `sync_state='linked'` and known case_id
5. Generate new `attempt_id`, increment `attempts` counter
6. Generate random `callback_capability` (32 bytes base64url), store verifier (SHA256 hash)
7. Retrieve workflow config from alert source (workflow_id, revision, webhook URL from config table)
8. Update delivery: `sync_state='pending'`, `next_attempt_at=now()`, `last_attempt_at=now()`
9. Return complete dispatch envelope (above schema)

**Transaction boundary:** prepare within transaction, dispatch HTTP outside, acknowledge receipt in separate transaction with idempotent receipt handling.

---

## 5. Receipt Models (backend/app/models.py additions)

### 5.1 TracecatReceipt (Pydantic Strict)
```python
from typing import Literal
from uuid import UUID
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', populate_by_name=True)

class CaseProjection(Strict):
    id: str = Field(min_length=1, max_length=200)
    short_id: str | None = Field(default=None, max_length=50)
    status: Literal['open','closed','investigating'] | None = None
    priority: Literal['unknown','low','medium','high','critical'] | None = None
    severity: Literal['unknown','informational','low','medium','high','critical','fatal'] | None = None
    verdict: Literal['unknown','benign','suspicious','malicious'] | None = None
    assignee_id: str | None = Field(default=None, max_length=100)
    updated_at: datetime
    payload_marker: dict  # must contain exact threathunter integration marker

class TracecatReceipt(Strict):
    contract_version: Literal['1.0']
    receipt_id: UUID
    delivery_id: UUID
    attempt_id: UUID
    message_id: UUID
    external_key: str = Field(min_length=1, max_length=200)
    operation: Literal['ensure','reconcile','refresh']
    result: Literal['created','found','refreshed','not_found','conflict','failed']
    workflow_id: str = Field(min_length=1, max_length=200)
    workflow_revision: str = Field(min_length=1, max_length=100)
    workflow_execution_id: str | None = Field(default=None, max_length=200)
    case: CaseProjection | None = None
    observed_at: datetime
    error_code: str | None = Field(default=None, max_length=100)
```

### 5.2 Callback Authentication (internal route handler)
```python
def validate_callback_capability(
    delivery_id: UUID,
    provided_capability: str,
    conn
) -> bool:
    """
    Constant-time comparison of callback capability.
    Retrieve stored verifier (SHA256 of original capability).
    Hash provided value and compare using secrets.compare_digest.
    """
    import hashlib, secrets
    row = conn.execute(
        'SELECT callback_capability_verifier FROM soc.deliveries WHERE delivery_id=%s',
        (delivery_id,)
    ).fetchone()
    if not row:
        return False
    expected = row['callback_capability_verifier']
    provided_hash = hashlib.sha256(provided_capability.encode()).hexdigest()
    return secrets.compare_digest(expected, provided_hash)
```

---

## 6. State Machine Diagram

```
[pending] 
  → dispatch webhook POST
  → [workflow_started] (on 2xx with wf_exec_id)
  → [awaiting_receipt]
  
[awaiting_receipt]
  → receipt callback success
  → [linked] (terminal success)
  
[awaiting_receipt]
  → receipt callback reports conflict
  → [conflict] (terminal, manual resolution)
  
[awaiting_receipt]
  → timeout / lost callback after potential create
  → [outcome_unknown]
  → read-only reconciliation
  → [reconciling]
  
[reconciling]
  → 1 exact match found
  → [linked]
  
[reconciling]  
  → 0 matches, create proven never committed
  → [pending] (new attempt authorized)
  
[reconciling]
  → 0 matches, create fate unknown
  → [blocked] (manual investigation required)
  
[reconciling]
  → >1 match
  → [conflict]

RULE: Once [outcome_unknown] or [reconciling], NEVER auto-retry create dispatch.
RULE: [blocked] and [conflict] require operator review before new delivery.
```

---

## 7. Implementation Checklist

### 7.1 Backend (soc-backend)
- [ ] Add `Repository.prepare_dispatch(conn, alert_id, operation)` method (section 4)
- [ ] Add POST `/api/v1/alerts/{alert_id}/case-ensure` route (section 1)
- [ ] Add POST `/api/v1/alerts/{alert_id}/case-refresh` route (section 2)
- [ ] Extend GET `/api/v1/alerts/{alert_id}/case-link` with new fields (section 3)
- [ ] Add `TracecatReceipt` and `CaseProjection` Pydantic models (section 5.1)
- [ ] Add internal POST `/internal/v1/tracecat/receipts` with capability validation (section 5.2)
- [ ] Add internal POST `/internal/v1/tracecat/deliveries/{delivery_id}/claim` (brief lease)
- [ ] Add internal POST `/internal/v1/tracecat/deliveries/{delivery_id}/create-permit` (one-use auth)
- [ ] Enforce state machine in `prepare_dispatch` and receipt handler (section 6)
- [ ] Never dispatch create if `sync_state IN ('outcome_unknown','reconciling','blocked','conflict')`
- [ ] Store callback_capability SHA256 verifier, compare constant-time
- [ ] Integration tests: idempotency, outcome_unknown blocking, receipt deduplication

### 7.2 Frontend (frontend-engineer)
- [ ] Add POST case-ensure call in `api.ts` with idempotencyKey generation (section 1.3)
- [ ] Add POST case-refresh call in `api.ts` (section 2.3)
- [ ] Update `CaseLink` TypeScript type with extended fields (section 3.1)
- [ ] Update case detail panel to show `sync_state`, `can_retry`, `error_code`
- [ ] Display "Refresh" button only if `sync_state='linked'` and not stale
- [ ] Display "Cannot retry" notice if `can_retry=false`
- [ ] Show workflow_execution_id as link to Tracecat UI if available
- [ ] Handle 409 gracefully (show existing job state, not error toast)
- [ ] Respect stale flag: show visual indicator if `stale=true`

### 7.3 Platform (tracecat-platform)
- [ ] Implement actual Tracecat webhook dispatch in `backend/app/integrations/tracecat/client.py`
- [ ] POST to `webhook_url` from `prepare_dispatch` result, include:
  - `contract_version`, `operation`, `message_id`, `delivery_id`, `attempt_id`
  - `alert_id`, `external_key`, `callback_capability` (in body, not query)
  - `scenario_id`, `run_id`, `provenance_kind`, `rule:{id,version}`
  - `summary`, `evidence_refs:[{event_time,event_id}]`
  - `known_case_id` (if refresh)
- [ ] Handle 2xx response: extract `wf_exec_id`, update delivery `sync_state='workflow_started'`
- [ ] Handle transport error: retry <=5 attempts with backoff, then mark `failed`
- [ ] Handle ambiguous result (timeout after 200): mark `outcome_unknown`, never auto-retry create
- [ ] Implement reconciliation worker:
  - Paginated `core.cases.list_cases(include_payload=true)` until exact marker match or exhaustion
  - 1 match: link case
  - 0 matches + uncertain create: mark `blocked`
  - >1 match: mark `conflict`
- [ ] Workflow provisioning: manually publish `th.case.ensure.v1`, `th.case.refresh.v1` in real Tracecat UI
- [ ] Verify native action names: `core.cases.create_case`, `core.cases.get_case`, `core.cases.list_cases`, `core.http_request`
- [ ] Store workflow_id, revision, webhook_url in backend config (not hardcoded)
- [ ] Configure callback URL as fixed reviewed path in workflow (not from trigger body)
- [ ] Never pass DB credentials, LLM keys, or sandbox tokens to Tracecat workflows

---

## 8. Security Boundaries (Non-Negotiable)

1. **CSRF:** All POST routes enforce CSRF token validation from authenticated session
2. **Idempotency:** `Idempotency-Key` header required, scoped by caller+route+resource
3. **Capability:** `callback_capability` is delivery-scoped random secret, constant-time verified
4. **No blind retry:** `outcome_unknown` blocks create dispatch until reconciliation completes
5. **Source isolation:** Alert source determines allowed Tracecat workspace/workflow; no cross-workspace leakage
6. **Webhook auth:** Published webhook has secret URL + optional `x-tracecat-api-key`; both backend-only
7. **Callback auth:** Internal `/internal/v1/tracecat/*` routes require scoped bridge bearer token + capability
8. **Case projection:** Read-only cache; never write to upstream case from local state
9. **Receipt deduplication:** Same `receipt_id` returns existing result; changed content = conflict
10. **Logging:** Redact all webhook URLs, capabilities, auth tokens; log only safe state/error codes

---

## 9. G5 Acceptance Criteria

POST case-ensure and case-refresh routes implemented with exact schemas above. GET case-link extended. State machine enforced. At least one test per:

1. First case-ensure creates pending delivery, returns 202
2. Duplicate ensure with same idempotency key returns existing delivery
3. Ensure with changed alert but same key returns 409 conflict
4. Refresh before ensure returns 409 mapping not found
5. Outcome_unknown state blocks create retry (returns existing blocked delivery)
6. Receipt callback with valid capability succeeds; invalid capability denied
7. Stale projection (observed_at > 60s ago) sets stale=true
8. Workflow_execution_id populated after successful webhook dispatch

Manual G0 verification: actual Tracecat workspace created, workflows published, one real webhook dispatch with receipt callback observed in backend logs.

---

---

## 10. Team-Lead Amendments (Version 1.1, 2026-12-21)

Three conflicts between the frozen spec and existing code were adjudicated by team-lead. These amendments are approved and effective; all engineers must follow them.

**A1 — Section 5.2 table name.** The spec referenced `soc.deliveries`, which does not exist. The authoritative table is `soc.tracecat_deliveries` (see `backend/app/tracecat_repository.py`). Capability verifier lookup must use the actual table/column schema. No new `soc.deliveries` table is to be created.

**A2 — Section 5.1 CaseProjection strictness.** The spec proposed restrictive Literal enums for status/priority/severity/verdict, but the existing bridge router (`backend/app/integrations/tracecat/router.py:26-34`) uses permissive string fields with length bounds, and 16 backend tests pass against that model. The bridge router model remains authoritative to avoid breaking the verified fence. Strict field validation is applied at the case-link response layer instead.

**A3 — Section 7.2 Refresh button condition.** The spec said "Display Refresh button only if sync_state='linked' and not stale", but Section 3.2 defines stale=true as "refresh recommended". A3 adjudication: show "Refresh from Tracecat" only when `sync_state='linked' && stale=true`. Frontend implementation already follows this. The "not stale" wording in 7.2 was a typo and is superseded.

**End of Frozen Specification. Version 1.1. No changes without team-lead written approval.**

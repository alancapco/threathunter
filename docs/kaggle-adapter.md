# Kaggle Cybersecurity Dataset Adapter

## Overview

This adapter converts the [Kaggle Cybersecurity Threat Detection Logs dataset](https://www.kaggle.com/datasets/aryan208/cybersecurity-threat-detection-logs) (6 million rows) into ThreatHunter EventInput format for ingestion.

## Dataset Mapping

| Kaggle Column | ThreatHunter Field | Notes |
|---------------|-------------------|-------|
| `timestamp` | `event_time` | Converted to UTC datetime |
| `source_ip` | `principal.external_id` | Treated as principal identity |
| `dest_ip` | `payload.dest_ip` | Stored in payload |
| `protocol` | `payload.protocol` | Stored in payload |
| `action` | `outcome` | "allowed" → success, "blocked" → failure |
| `threat_label` | `payload.threat_label` | benign/suspicious/malicious |
| `log_type` | `payload.log_type` | firewall/ids/application |
| `bytes_transferred` | `payload.bytes_transferred` | Stored in payload |
| `user_agent` | `payload.user_agent` | Stored in payload |
| `request_path` | Used for event type inference | See below |

## Event Type Inference

The adapter maps Kaggle logs to ThreatHunter event types using heuristics:

- **`auth.login`**: Logs with `/login`, `/auth`, or `/signin` in `request_path`
- **`file.read`**: Application logs with file-like paths (not `/`, `/health`, `/status`)
- **Unmapped**: Other logs are filtered out (requires schema extension)

## Mapping Statistics

Based on the dataset profile:
- **Total rows**: 6,000,000
- **Login paths** (~7% have `/login`): ~420,000 events
- **Application logs** (33%): ~2,000,000, of which file-like paths: ~1,000,000 events
- **Estimated mapped events**: ~1,400,000 (23%)
- **Filtered out**: ~4,600,000 (77% - firewall/IDS logs without suitable mapping)

## Prerequisites

1. Download the Kaggle dataset CSV
2. ThreatHunter backend running on `http://127.0.0.1:8088`
3. Valid intake token (obtain from operator login)

## Usage

### Step 1: Obtain Intake Token

```bash
cd /Users/alanyoung/Orico/code/capco/threathunter/backend

# Login as operator
curl -X POST http://127.0.0.1:8088/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"operator","password":"<your-password>"}' \
  -c cookies.txt

# Extract session cookie for subsequent requests
# The intake credential is configured in the backend
```

### Step 2: Set Environment Variable

```bash
# Use the intake token from backend configuration
export INTAKE_TOKEN="<intake-token-from-backend-config>"
```

### Step 3: Run Adapter

```bash
# Install dependencies
pip install httpx

# Full dataset ingestion (6M rows, ~1.4M events)
python backend/kaggle_adapter.py ~/Downloads/cybersecurity_logs.csv

# Limited test run (10K rows)
python backend/kaggle_adapter.py ~/Downloads/cybersecurity_logs.csv --limit 10000

# Custom API endpoint and batch size
python backend/kaggle_adapter.py ~/Downloads/cybersecurity_logs.csv \
  --api-base http://127.0.0.1:8088 \
  --batch-size 500 \
  --limit 100000
```

## Expected Output

```
Kaggle → ThreatHunter adapter
CSV: /Users/alanyoung/Downloads/cybersecurity_logs.csv
API: http://127.0.0.1:8088
Run ID: 3fa85f64-5717-4562-b3fc-2c963f66afa6
Batch size: 500

Batch 1: 450 accepted, 0 duplicates, 50 rejected
Batch 2: 480 accepted, 0 duplicates, 20 rejected
...

Summary:
  Total rows read: 10,000
  Mapped to events: 2,300 (23.0%)
  Successfully ingested: 2,250
  Batches sent: 5
```

## Limitations

1. **Event Type Coverage**: Only `auth.login` and `file.read` are mapped. Firewall/IDS logs without login or file access semantics are filtered out.
2. **Session Inference**: Sessions are synthesized from `source_ip` + hourly time window. Real session IDs are not available in the dataset.
3. **No Attack Chains**: The dataset is flat logs without explicit attack sequences. ThreatHunter's deterministic rule (5 failed logins → success → 20 reads) may not trigger without additional sequencing.
4. **Threat Labels Unused**: The original `threat_label` (benign/suspicious/malicious) is preserved in payload but not used for ThreatHunter detection logic.

## Extending the Mapping

To map additional Kaggle events, extend `infer_event_type()` in `kaggle_adapter.py`:

```python
def infer_event_type(row: dict) -> str | None:
    # Add new mappings here
    if row['log_type'] == 'firewall' and row['action'] == 'blocked':
        # Could map to a hypothetical 'network.blocked' event type
        # (requires schema extension in backend/app/models.py)
        return 'network.blocked'
    
    # Existing mappings...
```

Then update `backend/app/models.py` to add the new event type to the `Literal` union.

## Integration with ThreatHunter Rules

After ingestion, ThreatHunter will:
1. Store events in `soc.events` with provenance `replay:kaggle-cyber`
2. Run deterministic rule `repeated-login-session-reads@1`
3. Generate alerts if attack patterns are detected
4. Create Tracecat cases (if G0 provisioning is completed)

Query ingested events:

```bash
curl -X GET "http://127.0.0.1:8088/api/v1/events?source=replay:kaggle-cyber&from=2024-01-01T00:00:00Z&to=2024-12-31T23:59:59Z&limit=100" \
  -H "Cookie: th_session=<session-token>"
```

## Performance

- **Ingestion rate**: ~500 events/batch, ~1-2 batches/second (depends on backend worker)
- **Full dataset time**: ~1.4M events / 1000 events/sec ≈ 23 minutes
- **Database growth**: ~1.4M rows × ~1KB/row ≈ 1.4GB (plus indexes)

## Troubleshooting

**403 Forbidden**: Intake token is invalid or expired. Re-login and obtain fresh credentials.

**422 Validation Failed**: Event structure doesn't match schema. Check `event_type` requirements in `backend/app/models.py`.

**503 Service Unavailable**: Backend worker is not running or database is unavailable. Check `docker compose ps` and backend logs.

**High rejection rate**: Payload contains prohibited secret-like fields. Review `bounded()` validator in `EventInput`.

## Next Steps

1. **Enrich with Attack Scenarios**: Inject synthetic attack sequences (e.g., 5 failed logins from same IP, then success, then 20 file reads) to trigger ThreatHunter rules
2. **Custom Rules**: Add rules for Kaggle-specific patterns (e.g., high `bytes_transferred` + `threat_label=malicious`)
3. **Temporal Correlation**: Use Kaggle `threat_label` to validate ThreatHunter detection accuracy
4. **Extend Schema**: Add `network.blocked`, `ids.alert` event types for full Kaggle coverage

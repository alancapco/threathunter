#!/usr/bin/env python3
import requests
import json
import time
import uuid
from datetime import datetime, timezone

WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
API_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

# Generate proper UUIDs for delivery_id and attempt_id
test_delivery_id = str(uuid.uuid4())
test_external_key = f"TH-ALERT-{int(time.time())}"

payload = {
    "delivery_id": test_delivery_id,
    "operation": "ensure",
    "external_key": test_external_key,
    "alert_data": {
        "severity": "high",
        "source": "endpoint_detection",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "description": "Suspicious process execution detected"
    }
}

print("=" * 60)
print("ThreatHunter → Tracecat End-to-End Test")
print("=" * 60)
print(f"Testing with x-tracecat-api-key header...")
print(f"Delivery ID: {test_delivery_id}")
print(f"External Key: {test_external_key}")

response = requests.post(
    WEBHOOK_URL,
    json=payload,
    headers={
        "x-tracecat-api-key": API_KEY,
        "Content-Type": "application/json"
    },
    timeout=30
)

print(f"\nResponse Status: {response.status_code}")
try:
    print(json.dumps(response.json(), indent=2))
except:
    print(response.text)

if response.status_code in (200, 201, 202):
    print("\n✓ Webhook triggered successfully!")
    print(f"\n📋 Check workflow execution in Tracecat UI")
    print(f"📋 Check backend logs for delivery {test_delivery_id}")
else:
    print(f"\n✗ Failed with status {response.status_code}")

print("\n" + "=" * 60)

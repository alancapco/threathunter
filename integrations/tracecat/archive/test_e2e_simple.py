#!/usr/bin/env python3
"""End-to-end test without Authorization header - webhook URL contains secret."""

import requests
import json
import time
from datetime import datetime, timezone

WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"

test_delivery_id = f"test-delivery-{int(time.time())}"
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
print("ThreatHunter → Tracecat End-to-End Test (No Auth Header)")
print("=" * 60)
print(f"Delivery ID: {test_delivery_id}")
print(f"External Key: {test_external_key}")
print("\nPayload:")
print(json.dumps(payload, indent=2))

print("\n" + "-" * 60)
print("Triggering workflow...")
print("-" * 60)

response = requests.post(
    WEBHOOK_URL,
    json=payload,
    headers={"Content-Type": "application/json"},
    timeout=30
)

print(f"\nResponse Status: {response.status_code}")

try:
    response_data = response.json()
    print(f"Response Body:")
    print(json.dumps(response_data, indent=2))
except:
    print(f"Response Text: {response.text}")

if response.status_code in (200, 201, 202):
    print("\n✓ Webhook triggered successfully!")
    print(f"\n📋 Check workflow execution in Tracecat UI")
    print(f"📋 Check backend logs for delivery {test_delivery_id}")
else:
    print(f"\n✗ Failed with status {response.status_code}")

print("\n" + "=" * 60)

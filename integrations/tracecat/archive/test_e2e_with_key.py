#!/usr/bin/env python3
"""End-to-end test of ThreatHunter → Tracecat integration with API key."""

import requests
import json
import time
from datetime import datetime, timezone

# Test configuration
WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
API_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

# Sample alert payload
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
print("ThreatHunter → Tracecat End-to-End Test")
print("=" * 60)
print(f"\nTest Configuration:")
print(f"  Webhook URL: {WEBHOOK_URL}")
print(f"  Delivery ID: {test_delivery_id}")
print(f"  External Key: {test_external_key}")
print(f"\nPayload:")
print(json.dumps(payload, indent=2))

print("\n" + "-" * 60)
print("Triggering workflow via webhook...")
print("-" * 60)

try:
    # Try with Authorization header
    response = requests.post(
        WEBHOOK_URL,
        json=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_KEY}"
        },
        timeout=30
    )
    
    print(f"\nResponse Status: {response.status_code}")
    print(f"Response Headers: {dict(response.headers)}")
    
    try:
        response_data = response.json()
        print(f"Response Body:")
        print(json.dumps(response_data, indent=2))
    except:
        print(f"Response Text: {response.text}")
    
    if response.status_code in (200, 201, 202):
        print("\n✓ Webhook triggered successfully!")
        print("\nNext steps:")
        print("1. Check Tracecat UI for workflow execution")
        print("2. Check ThreatHunter backend logs for:")
        print(f"   - Delivery claim: /internal/v1/tracecat/deliveries/{test_delivery_id}/claim")
        print(f"   - Receipt callback: /internal/v1/tracecat/receipts")
        print("\n3. Verify in backend logs with:")
        print(f"   grep '{test_delivery_id}' backend.log")
    else:
        print(f"\n✗ Webhook trigger failed with status {response.status_code}")
        
except requests.exceptions.RequestException as e:
    print(f"\n✗ Request failed: {e}")
    if hasattr(e, 'response') and e.response is not None:
        print(f"Status: {e.response.status_code}")
        print(f"Response: {e.response.text}")

print("\n" + "=" * 60)

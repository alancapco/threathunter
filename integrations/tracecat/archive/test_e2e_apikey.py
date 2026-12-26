#!/usr/bin/env python3
"""Test with X-API-Key header."""

import requests
import json
import time
from datetime import datetime, timezone

WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
API_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

test_delivery_id = f"test-delivery-{int(time.time())}"
test_external_key = f"TH-ALERT-{int(time.time())}"

payload = {
    "delivery_id": test_delivery_id,
    "operation": "ensure",
    "external_key": test_external_key,
}

print("Testing with X-API-Key header...")

response = requests.post(
    WEBHOOK_URL,
    json=payload,
    headers={
        "Content-Type": "application/json",
        "X-API-Key": API_KEY
    },
    timeout=30
)

print(f"Status: {response.status_code}")
try:
    print(json.dumps(response.json(), indent=2))
except:
    print(response.text)

if response.status_code not in (200, 201, 202):
    print("\nTrying with X-Tracecat-Key...")
    response2 = requests.post(
        WEBHOOK_URL,
        json=payload,
        headers={
            "Content-Type": "application/json",
            "X-Tracecat-Key": API_KEY
        },
        timeout=30
    )
    print(f"Status: {response2.status_code}")
    try:
        print(json.dumps(response2.json(), indent=2))
    except:
        print(response2.text)

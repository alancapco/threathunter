#!/usr/bin/env python3
"""Test to see what data the webhook receives."""

import requests
import json
import time

WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
API_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

# Send a simple, clear payload
payload = {
    "delivery_id": "TEST-DELIVERY-123",
    "operation": "ensure",
    "external_key": "TH-ALERT-456",
    "debug": "testing trigger data access"
}

print("Sending test payload:")
print(json.dumps(payload, indent=2))
print()

response = requests.post(
    WEBHOOK_URL,
    json=payload,
    headers={
        "x-tracecat-api-key": API_KEY,
        "Content-Type": "application/json"
    },
    timeout=10
)

print(f"Response: {response.status_code}")
print(json.dumps(response.json(), indent=2))
print()
print("Check the execution in Tracecat UI to see how the trigger data appears.")
print("Look for the 'Trigger' or 'Input' section in the execution details.")

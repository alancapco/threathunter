#!/usr/bin/env python3
"""Try HTTP Basic Auth."""

import requests
from requests.auth import HTTPBasicAuth
import json

WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
API_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

payload = {
    "delivery_id": "test-basic-001",
    "operation": "ensure",
    "external_key": "TH-TEST-001"
}

# Try Basic Auth with API key as username
print("Trying: Basic Auth (API key as username, empty password)")
response = requests.post(
    WEBHOOK_URL, 
    json=payload, 
    auth=HTTPBasicAuth(API_KEY, ''),
    headers={"Content-Type": "application/json"},
    timeout=10
)
print(f"Status: {response.status_code}")
try:
    print(f"Response: {json.dumps(response.json(), indent=2)}")
except:
    print(f"Response: {response.text[:200]}")

if response.status_code not in (200, 201, 202):
    # Try with API key as password
    print("\nTrying: Basic Auth (empty username, API key as password)")
    response = requests.post(
        WEBHOOK_URL, 
        json=payload, 
        auth=HTTPBasicAuth('', API_KEY),
        headers={"Content-Type": "application/json"},
        timeout=10
    )
    print(f"Status: {response.status_code}")
    try:
        print(f"Response: {json.dumps(response.json(), indent=2)}")
    except:
        print(f"Response: {response.text[:200]}")

print("\n" + "="*60)

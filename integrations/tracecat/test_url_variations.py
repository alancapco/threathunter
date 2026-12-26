#!/usr/bin/env python3
"""Try API key in URL."""

import requests
import json

WORKFLOW_ID = "wf_0N4VMCmim21y45OyVvlcar"
WEBHOOK_SECRET = "bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
API_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

payload = {
    "delivery_id": "test-url-001",
    "operation": "ensure",
    "external_key": "TH-TEST-001"
}

# Try API key as third path segment
url1 = f"http://127.0.0.1:8089/api/webhooks/{WORKFLOW_ID}/{WEBHOOK_SECRET}/{API_KEY}"
print(f"Trying: webhook with API key as path segment")
print(f"URL: {url1}")

response = requests.post(url1, json=payload, headers={"Content-Type": "application/json"}, timeout=10)
print(f"Status: {response.status_code}")
try:
    print(f"Response: {json.dumps(response.json(), indent=2)}")
except:
    print(f"Response: {response.text[:200]}")

if response.status_code not in (200, 201, 202):
    # Try with just API key instead of secret
    url2 = f"http://127.0.0.1:8089/api/webhooks/{WORKFLOW_ID}/{API_KEY}"
    print(f"\nTrying: webhook with API key instead of secret")
    print(f"URL: {url2}")
    
    response = requests.post(url2, json=payload, headers={"Content-Type": "application/json"}, timeout=10)
    print(f"Status: {response.status_code}")
    try:
        print(f"Response: {json.dumps(response.json(), indent=2)}")
    except:
        print(f"Response: {response.text[:200]}")

print("\n" + "="*60)

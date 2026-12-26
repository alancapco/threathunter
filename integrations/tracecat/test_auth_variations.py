#!/usr/bin/env python3
"""Try different authentication patterns."""

import requests
import json

WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
API_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

payload = {
    "delivery_id": "test-auth-001",
    "operation": "ensure",
    "external_key": "TH-TEST-001"
}

auth_variations = [
    ("Authorization without Bearer", {"Authorization": API_KEY}),
    ("Authorization Api-Key", {"Authorization": f"Api-Key {API_KEY}"}),
    ("X-Webhook-Secret", {"X-Webhook-Secret": API_KEY}),
    ("Tracecat-Api-Key", {"Tracecat-Api-Key": API_KEY}),
]

for desc, headers in auth_variations:
    print(f"\nTrying: {desc}")
    headers["Content-Type"] = "application/json"
    
    try:
        response = requests.post(WEBHOOK_URL, json=payload, headers=headers, timeout=10)
        print(f"  Status: {response.status_code}")
        
        if response.status_code in (200, 201, 202):
            print(f"  ✓ SUCCESS!")
            try:
                print(f"  Response: {json.dumps(response.json(), indent=2)}")
            except:
                print(f"  Response: {response.text}")
            break
        else:
            try:
                print(f"  Response: {response.json().get('detail', response.text)}")
            except:
                print(f"  Response: {response.text[:100]}")
    except Exception as e:
        print(f"  Error: {e}")

print("\n" + "="*60)

#!/usr/bin/env python3
import requests
import json
import time
from datetime import datetime, timezone

WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"
SERVICE_KEY = "tc_sk_U9UwKx22Ajdbp4cKDF9ctYA2gBsI7G6asr6ctmzC84p"

payload = {
    "delivery_id": f"test-{int(time.time())}",
    "operation": "ensure",
    "external_key": f"TH-{int(time.time())}"
}

# Try as service key in Authorization header
print("Testing with service key in Authorization header...")
response = requests.post(
    WEBHOOK_URL,
    json=payload,
    headers={
        "Authorization": f"Bearer {SERVICE_KEY}",
        "Content-Type": "application/json"
    },
    timeout=10
)
print(f"Status: {response.status_code}")
try:
    print(json.dumps(response.json(), indent=2))
except:
    print(response.text)

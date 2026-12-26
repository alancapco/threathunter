#!/usr/bin/env python3
import requests
import json
import time
from datetime import datetime, timezone

# Try without any authentication at all
WEBHOOK_URL = "http://127.0.0.1:8089/api/webhooks/wf_0N4VMCmim21y45OyVvlcar/bab07eff343842c5db94b4f11e14929c029ec8aadb110e8b62026f58129e2305"

payload = {
    "delivery_id": f"test-{int(time.time())}",
    "operation": "ensure",
    "external_key": f"TH-{int(time.time())}"
}

print(f"Testing webhook WITHOUT authentication...")
response = requests.post(WEBHOOK_URL, json=payload, timeout=10)
print(f"Status: {response.status_code}")
try:
    print(json.dumps(response.json(), indent=2))
except:
    print(response.text)

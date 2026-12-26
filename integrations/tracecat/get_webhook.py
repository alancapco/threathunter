import requests

# Login with form authentication
login_resp = requests.post(
    "http://localhost:8089/api/auth/login",
    data={"username": "operator@capco.com", "password": "capco123"},
    headers={"Content-Type": "application/x-www-form-urlencoded"}
)
login_resp.raise_for_status()
cookies = login_resp.cookies

# Get workspace ID
workspace_id = "53bf9c81-6286-4dbc-8b88-d62a71d15285"

# List workflows
workflows_resp = requests.get(
    f"http://localhost:8089/api/workspaces/{workspace_id}/workflows",
    cookies=cookies
)
workflows = workflows_resp.json()

# Find our test workflow
for wf in workflows.get('items', workflows if isinstance(workflows, list) else []):
    if "Case Ensure Test" in wf.get("title", ""):
        print(f"Workflow ID: {wf['id']}")
        print(f"Title: {wf['title']}")
        print(f"Status: {wf.get('status', 'unknown')}")
        
        # Get full workflow details
        wf_detail_resp = requests.get(
            f"http://localhost:8089/api/workspaces/{workspace_id}/workflows/{wf['id']}",
            cookies=cookies
        )
        wf_detail = wf_detail_resp.json()
        webhook_secret = wf_detail.get('webhook_secret', 'N/A')
        print(f"Webhook Secret: {webhook_secret}")
        print(f"Webhook Active: {wf_detail.get('webhook_active', False)}")
        print(f"\nWebhook URL:")
        webhook_url = f"http://localhost:8089/api/webhooks/{wf['id']}/{webhook_secret}"
        print(webhook_url)
        
        # Save for test script
        import json
        with open('webhook_config.json', 'w') as f:
            json.dump({
                'workflow_id': wf['id'],
                'webhook_secret': webhook_secret,
                'webhook_url': webhook_url,
                'status': wf.get('status'),
                'webhook_active': wf_detail.get('webhook_active')
            }, f, indent=2)
        print("\n✓ Saved to webhook_config.json")
        break

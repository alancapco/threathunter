#!/usr/bin/env python3
"""Approval-gated Tracecat workflow provisioning through the official API.

Default is dry-run. Mutating flags are explicit; no secrets are printed and no
git commit is made. Workflow publication and webhook secret/API-key generation
require the corresponding explicit flags and must only be used after approval.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
from typing import Any

import httpx
import yaml


BASE_DIR = Path(__file__).resolve().parent
WORKFLOW_SPECS = {
    'ensure': ('workflow-ensure.yaml', 'th.case.ensure.v1'),
    'reconcile': ('workflow-reconcile.yaml', 'th.case.reconcile.v1'),
    'refresh': ('workflow-refresh.yaml', 'th.case.refresh.v1'),
}
IDENTITY_VARS = {
    'ensure': ('threathunter_workflow_id', 'threathunter_workflow_revision'),
    'reconcile': ('threathunter_reconcile_workflow_id', 'threathunter_reconcile_workflow_revision'),
    'refresh': ('threathunter_refresh_workflow_id', 'threathunter_refresh_workflow_revision'),
}


class DeployError(RuntimeError):
    pass


class TracecatDeployer:
    def __init__(self, api_url: str, workspace_id: str):
        self.api_url = api_url.rstrip('/')
        self.workspace_id = workspace_id
        self.session = httpx.Client(
            base_url=self.api_url, follow_redirects=False, trust_env=False,
            timeout=httpx.Timeout(30.0),
        )

    def _request(
        self, method: str, path: str, *, expected: tuple[int, ...] = (200, 201, 204),
        **kwargs: Any,
    ) -> httpx.Response | None:
        response = self.session.request(method, path, **kwargs)
        if response.status_code not in expected:
            # For debugging: print error detail on 4xx/5xx
            if response.status_code >= 400:
                try:
                    error_detail = response.json()
                    print(f'Error detail: {error_detail}', file=__import__("sys").stderr)
                except Exception:
                    pass
            raise DeployError(f'{method} {path} returned HTTP {response.status_code}')
        return response if response.status_code != 204 else None

    def login(self, email: str, password: str) -> None:
        self._request(
            'POST', '/auth/login',
            data={'grant_type': 'password', 'username': email, 'password': password, 'scope': ''},
        )

    def find_workflow(self, alias: str) -> str | None:
        cursor = None
        while True:
            path = f'/workspaces/{self.workspace_id}/workflows?limit=100'
            if cursor:
                path += f'&cursor={cursor}'
            response = self._request('GET', path)
            payload = response.json() if response else {}
            for workflow in payload.get('items', []):
                if workflow.get('alias') == alias:
                    return str(workflow['id'])
            if not payload.get('has_more'):
                return None
            cursor = payload.get('next_cursor')
            if not cursor:
                return None

    def create_workflow(self, name: str) -> str:
        filename, alias = WORKFLOW_SPECS[name]
        path = BASE_DIR / filename
        document = yaml.safe_load(path.read_text())
        definition = document['definition']
        response = self._request(
            'POST', f'/workspaces/{self.workspace_id}/workflows',
            data={'title': definition['title'], 'description': definition['description']},
            files={'file': (filename, path.read_bytes(), 'application/x-yaml')},
        )
        workflow_id = str(response.json()['id'])
        self._request(
            'PATCH', f'/workspaces/{self.workspace_id}/workflows/{workflow_id}',
            json={'alias': alias},
        )
        return workflow_id

    def replace_draft(self, workflow_id: str, name: str) -> str:
        definition = yaml.safe_load((BASE_DIR / WORKFLOW_SPECS[name][0]).read_text())['definition']
        draft = self._request(
            'GET', f'/workspaces/{self.workspace_id}/workflows/{workflow_id}/draft'
        ).json()
        document = {
            'metadata': {
                'title': definition['title'],
                'description': definition['description'],
                'status': 'offline',
            },
            'definition': {
                'entrypoint': definition['entrypoint'],
                'actions': definition['actions'],
                'config': definition.get('config', {}),
                'returns': definition.get('returns'),
            },
        }
        body = {'document': document, 'base_revision': draft['draft_revision']}
        updated = self._request(
            'PUT', f'/workspaces/{self.workspace_id}/workflows/{workflow_id}/draft',
            json=body,
        ).json()
        return str(updated['draft_revision'])

    def commit(self, workflow_id: str) -> dict[str, Any]:
        response = self._request(
            'POST', f'/workspaces/{self.workspace_id}/workflows/{workflow_id}/commit'
        )
        return response.json() if response else {}

    def publish(self, workflow_id: str, message: str) -> dict[str, Any]:
        response = self._request(
            'POST', f'/workspaces/{self.workspace_id}/workflows/{workflow_id}/publish',
            json={'message': message, 'branch': None, 'create_pr': False,
                  'pr_base_branch': None},
        )
        return response.json() if response else {}

    def configure_webhook(self, workflow_id: str) -> dict[str, Any]:
        body = {
            'status': 'online',
            'methods': ['POST'],
            'entrypoint_ref': 'claim_delivery',
            'allowlisted_cidrs': [],
            'include_headers': False,
        }
        path = f'/workspaces/{self.workspace_id}/workflows/{workflow_id}/webhook'
        existing = self._request('GET', path, expected=(200, 404))
        method = 'PATCH' if existing else 'POST'
        response = self._request(method, path, json=body)
        return response.json() if response else {}

    def generate_api_key(self, workflow_id: str) -> dict[str, Any]:
        response = self._request(
            'POST',
            f'/workspaces/{self.workspace_id}/workflows/{workflow_id}/webhook/api-key',
        )
        return response.json() if response else {}

    def workflow_revision(self, workflow_id: str) -> str:
        workflow = self._request(
            'GET', f'/workspaces/{self.workspace_id}/workflows/{workflow_id}'
        ).json()
        # New workflows may not have version yet; use "0" as placeholder
        return str(workflow.get('version', '0'))

    def set_identity_vars(self, name: str, workflow_id: str, revision: str) -> None:
        id_name, revision_name = IDENTITY_VARS[name]
        for variable_name, value in ((id_name, workflow_id), (revision_name, revision)):
            path = f'/workspaces/{self.workspace_id}/variables/{variable_name}'
            existing = self._request('GET', path, expected=(200, 404))
            body = {'values': {'value': value}, 'environment': 'default'}
            if existing and existing.status_code == 200:
                variable_id = str(existing.json()['id'])
                self._request(
                    'POST', f'/workspaces/{self.workspace_id}/variables/{variable_id}',
                    json=body,
                )
            else:
                self._request(
                    'POST', f'/workspaces/{self.workspace_id}/variables',
                    json={'name': variable_name, 'description': 'ThreatHunter pinned workflow identity',
                          **body},
                )


def write_secret(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        json.dump(payload, handle, indent=2)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api-url', default='http://127.0.0.1:8089/api')
    parser.add_argument('--workspace-id', required=True)
    parser.add_argument('--email', required=True)
    parser.add_argument('--workflow', choices=WORKFLOW_SPECS, action='append')
    parser.add_argument('--create', action='store_true', help='Create workflow objects')
    parser.add_argument('--draft', action='store_true', help='Replace workflow drafts from YAML')
    parser.add_argument('--commit', action='store_true', help='Commit drafts')
    parser.add_argument('--identity-vars', action='store_true',
                        help='Write pinned workflow id/revision to workspace variables')
    parser.add_argument('--publish', action='store_true', help='Publish committed workflows')
    parser.add_argument('--publish-message', default='ThreatHunter approved provisioning')
    parser.add_argument('--webhook', action='store_true', help='Create/update webhook config')
    parser.add_argument('--api-key', action='store_true', help='Generate webhook API key')
    parser.add_argument('--webhook-output', type=Path, help='mode0600 file for webhook secret/URL')
    parser.add_argument('--api-key-output', type=Path, help='mode0600 file for generated API key')
    parser.add_argument('--receipt-output', type=Path, help='safe non-secret deployment receipt')
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    names = args.workflow or list(WORKFLOW_SPECS)
    action_flags = (args.create, args.draft, args.commit, args.identity_vars,
                    args.publish, args.webhook, args.api_key)
    if not any(action_flags):
        print(f'DRY RUN: validate {len(names)} YAML files; no API mutations requested')
        for name in names:
            document = yaml.safe_load((BASE_DIR / WORKFLOW_SPECS[name][0]).read_text())
            print(f'  {WORKFLOW_SPECS[name][1]}: {len(document["definition"]["actions"])} actions')
        return 0
    if args.api_key and not args.api_key_output:
        raise SystemExit('--api-key requires --api-key-output (mode0600)')
    if args.webhook and not args.webhook_output:
        raise SystemExit('--webhook requires --webhook-output (mode0600)')

    password = os.environ.get('TRACECAT_PASSWORD') or getpass.getpass('Tracecat password: ')
    deployer = TracecatDeployer(args.api_url, args.workspace_id)
    deployer.login(args.email, password)

    receipt: dict[str, Any] = {'workspace_id': args.workspace_id, 'workflows': {}}
    webhooks_accumulator: dict[str, Any] = {}
    api_keys_accumulator: dict[str, Any] = {}
    
    for name in names:
        workflow_id = deployer.find_workflow(WORKFLOW_SPECS[name][1])
        if args.create and not workflow_id:
            workflow_id = deployer.create_workflow(name)
        if not workflow_id:
            raise DeployError(f'workflow {name} not found; run with --create first')
        item: dict[str, Any] = {'workflow_id': workflow_id}
        # Set identity vars BEFORE draft to allow DSL expressions to reference them
        if args.identity_vars:
            revision = deployer.workflow_revision(workflow_id)
            deployer.set_identity_vars(name, workflow_id, revision)
            item['identity_vars_configured'] = True
        if args.draft:
            item['draft_revision'] = deployer.replace_draft(workflow_id, name)
        if args.commit:
            item['commit'] = deployer.commit(workflow_id)
            # Update identity vars with committed revision if needed
            if args.identity_vars:
                new_revision = deployer.workflow_revision(workflow_id)
                if new_revision != revision:
                    deployer.set_identity_vars(name, workflow_id, new_revision)
                    item['identity_vars_updated_after_commit'] = True
        if args.publish:
            item['publish'] = deployer.publish(workflow_id, args.publish_message)
        if args.webhook:
            webhook = deployer.configure_webhook(workflow_id)
            webhooks_accumulator[name] = webhook
            item['webhook_configured'] = True
        if args.api_key:
            api_key = deployer.generate_api_key(workflow_id)
            api_keys_accumulator[name] = api_key
            item['api_key_generated'] = True
        receipt['workflows'][name] = item
        print(f'{name}: workflow_id={workflow_id}')
    
    # Write all webhooks and API keys once at the end
    if args.webhook and webhooks_accumulator:
        write_secret(args.webhook_output, webhooks_accumulator)
    if args.api_key and api_keys_accumulator:
        write_secret(args.api_key_output, api_keys_accumulator)
    if args.receipt_output:
        args.receipt_output.write_text(json.dumps(receipt, indent=2) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

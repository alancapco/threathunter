"""Static and pinned-runtime validation for the real Tracecat case workflows.

These tests are labelled contract checks for configuration-as-code; they are
not evidence of a live workflow run or a real receipt.
"""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest
import yaml


PROVISIONING = Path(__file__).resolve().parents[3] / 'integrations' / 'tracecat' / 'provisioning'
WORKFLOWS = {
    name: PROVISIONING / f'workflow-{name}.yaml'
    for name in ('ensure', 'reconcile', 'refresh')
}
RECEIPT_FIELDS = frozenset({
    'contract_version', 'receipt_id', 'delivery_id', 'attempt_id', 'message_id',
    'external_key', 'operation', 'result', 'workflow_id', 'workflow_revision',
    'workflow_execution_id', 'case', 'observed_at', 'error_code',
})
CALLBACK_URL = 'http://threathunter-soc-api:8088/internal/v1/tracecat/receipts'


def load(name: str) -> dict:
    data = yaml.safe_load(WORKFLOWS[name].read_text())
    assert set(data) == {'definition'}
    return data['definition']


def actions(definition: dict) -> dict[str, dict]:
    result = {action['ref']: action for action in definition['actions']}
    assert len(result) == len(definition['actions'])
    return result


def walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)
    elif value is not None:
        yield str(value)


@pytest.mark.parametrize('name', list(WORKFLOWS))
def test_dsl_structure_and_boundaries(name: str):
    definition = load(name)
    refs = actions(definition)
    assert definition['entrypoint']['ref'] == 'claim_delivery'
    assert definition['triggers'][0]['type'] == 'webhook'
    for action in refs.values():
        for dependency in action.get('depends_on', []):
            assert dependency.removesuffix('.error') in refs
    text = '\n'.join(walk(definition))
    for forbidden in ('host.docker.internal', 'case_title', 'WORKFLOW.',
                      'inputs.', 'outcome:', 'case_id:', '0.0.0.0'):
        assert forbidden not in text
    urls = {item for item in walk(definition) if item.startswith('http://')}
    assert urls and all(
        item.startswith('http://threathunter-soc-api:8088/internal/v1/tracecat/')
        for item in urls
    )


@pytest.mark.parametrize('name', list(WORKFLOWS))
def test_claim_and_receipt_contract(name: str):
    by_ref = actions(load(name))
    claim = by_ref['claim_delivery']
    assert claim['action'] == 'core.http_request'
    payload = claim['args']['payload']
    assert set(payload) == {
        'attempt_id', 'operation', 'external_key', 'workflow_id', 'workflow_revision',
    }
    assert payload['attempt_id'] == '${{ TRIGGER.attempt_id }}'
    assert payload['external_key'] == '${{ TRIGGER.external_key }}'
    assert payload['workflow_id'].endswith('.value }}')
    assert payload['workflow_revision'].endswith('.value }}')
    receipts = [a for a in by_ref.values()
                if a.get('args', {}).get('url') == CALLBACK_URL]
    assert receipts
    for action in receipts:
        headers = action['args']['headers']
        assert headers['x-tracecat-callback-capability'] == '${{ TRIGGER.callback_capability }}'
        payload = action['args']['payload']
        assert set(payload) == RECEIPT_FIELDS
        assert payload['observed_at'] == '${{ FN.to_isoformat(FN.utcnow()) }}'
        assert payload['workflow_execution_id'] == '${{ ENV.workflow.execution_id }}'


def test_ensure_uses_permit_before_single_create():
    by_ref = actions(load('ensure'))
    lookup = [a for a in by_ref.values() if a['action'] == 'core.cases.list_cases']
    assert len(lookup) == 10
    for action in lookup:
        assert action['args']['paginate'] is True
        assert action['args']['include_payload'] is True
        assert action['args']['limit'] == 200
        assert action['args']['payload_fields'] == ['external_key']
    permit = by_ref['request_create_permit']
    assert permit['args']['payload']['lookup_complete'] == '${{ ACTIONS.scan_complete.result }}'
    assert permit['args']['payload']['matches'] == []
    create = by_ref['create_case']
    assert create['action'] == 'core.cases.create_case'
    assert create['retry_policy']['max_attempts'] == 1
    assert 'request_create_permit' in create['depends_on']
    assert create['args']['summary'] == '${{ TRIGGER.summary }}'
    marker = create['args']['payload']
    assert {'contract_version', 'external_key', 'alert_id', 'run_id',
            'provenance_kind'} <= set(marker)
    assert 'callback_capability' not in marker


@pytest.mark.parametrize('name', ('reconcile', 'refresh'))
def test_readonly_workflows_never_create(name: str):
    by_ref = actions(load(name))
    assert not any(a['action'] == 'core.cases.create_case' for a in by_ref.values())
    assert not any('create-permit' in str(a) for a in by_ref.values())


def test_refresh_reads_only_known_case():
    by_ref = actions(load('refresh'))
    assert by_ref['get_case_state']['action'] == 'core.cases.get_case'
    assert by_ref['get_case_state']['args']['case_id'] == '${{ TRIGGER.known_case_id }}'
    assert 'verify_marker' in by_ref


def test_pinned_runtime_accepts_all_workflows():
    if shutil.which('docker') is None or subprocess.run(
        ['docker', 'inspect', 'threathunter-tracecat-api'],
        capture_output=True, check=False,
    ).returncode != 0:
        pytest.skip('pinned Tracecat API container is not running')
    for name, path in WORKFLOWS.items():
        result = subprocess.run(
            ['docker', 'exec', '-i', 'threathunter-tracecat-api', 'python', '-c',
             'import sys,yaml; from tracecat.workflow.management.schemas import '
             'ExternalWorkflowDefinition; d=ExternalWorkflowDefinition.model_validate('
             "yaml.safe_load(open('/dev/stdin'))); print(d.definition.title)"],
            input=path.read_bytes(), capture_output=True, check=False,
        )
        assert result.returncode == 0, (name, result.stderr.decode()[-2000:])

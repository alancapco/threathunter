"""LABELLED TEST DOUBLES: strict 7.3 dispatch, safe retry, bounded lookup.

These do not certify live Tracecat G0/G5. They exercise the adapter contract
with httpx.MockTransport and fakes only.
"""
from __future__ import annotations
from pathlib import Path
import sys
import unittest
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))
from app.integrations.tracecat.client import (
    TracecatConfig, TracecatWebhookClient, TracecatCaseLookup,
    build_dispatch_payload, DISPATCH_FIELDS,
)

WF = 'wf_contract_double'
URL = 'http://127.0.0.1:8089/api/webhooks/' + WF + '/labelled-secret'


def cfg(enabled=True, operation='ensure'):
    return TracecatConfig(URL, 'labelled-api-key', operation, WF, 'rev-labelled', enabled)


def payload(operation='ensure', **overrides):
    value = {
        'contract_version': '1.0', 'operation': operation,
        'message_id': 'm-1', 'delivery_id': 'd-1', 'attempt_id': 'a-1',
        'alert_id': 'al-1', 'external_key': 'th-1',
        'callback_capability': 'cap-1', 'scenario_id': 's-1', 'run_id': 'r-1',
        'provenance_kind': 'synthetic_replay', 'rule': {'id': 'rule-1', 'version': '1'},
        'summary': '[SYNTHETIC] test', 'evidence_refs': [{'event_time': '2026-01-01T00:00:00Z', 'event_id': 'e-1'}],
        'known_case_id': None,
    }
    value.update(overrides)
    return value


class StrictPayloadTests(unittest.TestCase):
    def test_exact_field_set(self):
        built = build_dispatch_payload(payload(), 'ensure')
        self.assertEqual(set(built), DISPATCH_FIELDS)
        with self.assertRaises(ValueError):
            build_dispatch_payload(payload(extra='x'), 'ensure')
        without = payload()
        del without['attempt_id']
        with self.assertRaises(ValueError):
            build_dispatch_payload(without, 'ensure')

    def test_operation_and_rule_shape(self):
        with self.assertRaises(ValueError):
            build_dispatch_payload(payload(), 'refresh')
        with self.assertRaises(ValueError):
            build_dispatch_payload(payload(rule={'id': 'x'}), 'ensure')
        with self.assertRaises(ValueError):
            build_dispatch_payload(payload(evidence_refs=[{'event_id': 'e'}]), 'ensure')


class DispatchTests(unittest.TestCase):
    def test_header_is_x_tracecat_api_key_only(self):
        seen = {}

        def handler(request):
            seen['auth'] = request.headers.get('x-tracecat-api-key')
            seen['authorization'] = request.headers.get('authorization')
            return httpx.Response(200, json={'wf_id': WF, 'wf_exec_id': 'exec-1'})

        result = TracecatWebhookClient(cfg(), transport=httpx.MockTransport(handler)).send(payload())
        self.assertEqual(result.state, 'workflow_started')
        self.assertEqual(result.workflow_execution_id, 'exec-1')
        self.assertEqual(seen['auth'], 'labelled-api-key')
        self.assertIsNone(seen['authorization'])

    def test_non_2xx_never_retried(self):
        seen = []

        def handler(request):
            seen.append(1)
            return httpx.Response(500, text='err')

        result = TracecatWebhookClient(cfg(), transport=httpx.MockTransport(handler)).send(payload())
        self.assertEqual(result.state, 'outcome_unknown')
        self.assertEqual(len(seen), 1)

    def test_connect_error_retried_but_bounded_then_dead_letter(self):
        seen = []

        def handler(request):
            seen.append(1)
            raise httpx.ConnectError('labelled refused')

        client = TracecatWebhookClient(cfg(), transport=httpx.MockTransport(handler), sleep=lambda _: None)
        result = client.send(payload())
        self.assertEqual(result.state, 'dead_letter')
        self.assertEqual(len(seen), 5)

    def test_connect_error_then_success(self):
        seen = []

        def handler(request):
            seen.append(1)
            if len(seen) < 3:
                raise httpx.ConnectError('labelled transient')
            return httpx.Response(200, json={'wf_id': WF, 'wf_exec_id': 'exec-2'})

        client = TracecatWebhookClient(cfg(), transport=httpx.MockTransport(handler), sleep=lambda _: None)
        result = client.send(payload())
        self.assertEqual(result.state, 'workflow_started')
        self.assertEqual(len(seen), 3)

    def test_read_timeout_ambiguous_never_retried(self):
        seen = []

        def handler(request):
            seen.append(1)
            raise httpx.ReadTimeout('labelled timeout after send')

        result = TracecatWebhookClient(cfg(), transport=httpx.MockTransport(handler), sleep=lambda _: None).send(payload())
        self.assertEqual(result.state, 'outcome_unknown')
        self.assertEqual(result.error_code, 'WEBHOOK_RESPONSE_UNCONFIRMED')
        self.assertEqual(len(seen), 1)

    def test_malformed_or_wrong_workflow_unknown(self):
        for body in ({'wf_id': WF}, {'wf_id': 'other', 'wf_exec_id': 'x'}, [], {'wf_id': WF, 'wf_exec_id': 1}):
            with self.subTest(body=body):
                result = TracecatWebhookClient(
                    cfg(), transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body))
                ).send(payload())
                self.assertEqual(result.state, 'outcome_unknown')

    def test_disabled_zero_calls(self):
        def unexpected(request):
            raise AssertionError('disabled must not call')

        self.assertEqual(TracecatWebhookClient(cfg(False), transport=httpx.MockTransport(unexpected)).send(payload()).state, 'blocked')

    def test_secret_never_in_repr_or_log(self):
        import io
        import logging
        self.assertNotIn('labelled-secret', repr(cfg()))
        self.assertNotIn('labelled-api-key', repr(cfg()))
        stream = io.StringIO()
        logger = logging.getLogger('httpx')
        handler = logging.StreamHandler(stream)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            TracecatWebhookClient(
                cfg(), transport=httpx.MockTransport(lambda _: httpx.Response(200, json={'wf_id': WF, 'wf_exec_id': 'e'}))
            ).send(payload())
            self.assertNotIn('labelled-secret', stream.getvalue())
        finally:
            logger.removeHandler(handler)


class LookupTests(unittest.TestCase):
    def lookup(self, handler, *, max_pages=20, page_size=100):
        base = 'http://127.0.0.1:8089/api'
        client = TracecatCaseLookup(
            api_base_url=base, workspace_id='ws-1', token_provider=lambda: 'labelled-token',
            transport=httpx.MockTransport(handler), max_pages=max_pages, page_size=page_size,
        )
        return client.lookup(external_key='th-1')

    def test_one_match_across_pages(self):
        pages = [
            {'items': [{'id': 'c0', 'payload': {'external_key': 'other'}}], 'has_more': True, 'next_cursor': 'c1'},
            {'items': [{'id': 'c1', 'payload': {'external_key': 'th-1'}}], 'has_more': False, 'next_cursor': None},
        ]
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json=pages[len(calls) - 1])

        result = self.lookup(handler)
        self.assertEqual(result.status, 'one')
        self.assertEqual(result.cases[0]['id'], 'c1')
        self.assertEqual(calls[1].url.params.get('cursor'), 'c1')

    def test_zero_and_conflict(self):
        self.assertEqual(self.lookup(lambda _: httpx.Response(200, json={'items': [], 'has_more': False})).status, 'none')
        two = {'items': [
            {'id': 'c1', 'payload': {'external_key': 'th-1'}},
            {'id': 'c2', 'payload': {'external_key': 'th-1'}},
        ], 'has_more': False}
        self.assertEqual(self.lookup(lambda _: httpx.Response(200, json=two)).status, 'conflict')

    def test_incomplete_on_page_limit_and_api_failure(self):
        never_done = {'items': [], 'has_more': True, 'next_cursor': 'x'}
        self.assertEqual(self.lookup(lambda _: httpx.Response(200, json=never_done), max_pages=3).status, 'incomplete')
        self.assertEqual(self.lookup(lambda _: httpx.Response(500)).error_code, 'CASE_LIST_FAILED')

    def test_cursor_loop_detected(self):
        seen = []

        def handler(request):
            seen.append(1)
            return httpx.Response(200, json={'items': [], 'has_more': True, 'next_cursor': 'same'})

        result = self.lookup(handler)
        self.assertEqual(result.status, 'incomplete')
        self.assertEqual(result.error_code, 'CURSOR_LOOP')


if __name__ == '__main__':
    unittest.main()

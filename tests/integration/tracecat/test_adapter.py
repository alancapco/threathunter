"""LABELLED TEST DOUBLES: these tests do not certify live Tracecat G0/G5."""
from __future__ import annotations
from pathlib import Path
import sys
import unittest
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
from app.integrations.tracecat.client import TracecatConfig, TracecatWebhookClient
from app.integrations.tracecat.router import build_router
from fastapi import FastAPI
from fastapi.testclient import TestClient

WF='wf_test_double'
URL='http://127.0.0.1:8089/api/webhooks/'+WF+'/labelled-test-secret'

def config(enabled=True):
    return TracecatConfig(URL,'labelled-test-key','ensure',WF,'rev-test',enabled)

def valid_payload():
    return {
        'contract_version':'1.0','operation':'ensure','message_id':'m','delivery_id':'d',
        'attempt_id':'a','alert_id':'al','external_key':'th','callback_capability':'cap',
        'scenario_id':'s','run_id':'r','provenance_kind':'synthetic_replay',
        'rule':{'id':'rule','version':'1'},'summary':'[SYNTHETIC] test',
        'evidence_refs':[{'event_time':'2026-01-01T00:00:00Z','event_id':'e'}],'known_case_id':None,
    }

class TransportTests(unittest.TestCase):
    def test_disabled_makes_zero_calls(self):
        def unexpected(request): raise AssertionError('disabled must not call')
        result=TracecatWebhookClient(config(False),transport=httpx.MockTransport(unexpected)).send(valid_payload())
        self.assertEqual(result.state,'blocked')
    def test_timeout_is_unknown_and_never_retried(self):
        seen=[]
        def timeout(request):
            seen.append(request)
            raise httpx.ReadTimeout('labelled timeout')
        result=TracecatWebhookClient(config(),transport=httpx.MockTransport(timeout)).send(valid_payload())
        self.assertEqual(result.state,'outcome_unknown')
        self.assertEqual(len(seen),1)
    def test_native_start_does_not_claim_case_completion(self):
        def started(request):
            self.assertEqual(request.headers['x-tracecat-api-key'],'labelled-test-key')
            return httpx.Response(200,json={'message':'started','wf_id':WF,'wf_exec_id':'exec_test_double'})
        result=TracecatWebhookClient(config(),transport=httpx.MockTransport(started)).send(valid_payload())
        self.assertEqual(result.state,'workflow_started')
    def test_redirect_not_followed(self):
        seen=[]
        def redirect(request):
            seen.append(request)
            return httpx.Response(302,headers={'location':'https://not-allowed.invalid'})
        self.assertEqual(TracecatWebhookClient(config(),transport=httpx.MockTransport(redirect)).send(valid_payload()).state,'outcome_unknown')
        self.assertEqual(len(seen),1)
    def test_large_reply_and_wrong_workflow_unknown(self):
        for response in [httpx.Response(200,content=b'x'*17000),httpx.Response(200,json={'wf_id':'wrong','wf_exec_id':'x'})]:
            with self.subTest(response=response):
                result=TracecatWebhookClient(config(),transport=httpx.MockTransport(lambda _:response)).send(valid_payload())
                self.assertEqual(result.state,'outcome_unknown')
    def test_httpx_log_does_not_expose_webhook_secret(self):
        import logging
        import io
        stream=io.StringIO()
        logger=logging.getLogger('httpx')
        previous=logger.level
        handler=logging.StreamHandler(stream)
        logger.addHandler(handler); logger.setLevel(logging.INFO)
        try:
            TracecatWebhookClient(config(),transport=httpx.MockTransport(lambda _:httpx.Response(200,json=[]))).send(valid_payload())
            self.assertNotIn('labelled-test-secret',stream.getvalue())
        finally:
            logger.removeHandler(handler); logger.setLevel(previous)
    def test_secret_not_in_configuration_repr(self):
        self.assertNotIn('labelled-test-secret',repr(config()))
        self.assertNotIn('labelled-test-key',repr(config()))
    def test_url_policy(self):
        for url in ['http://10.0.0.1/api/webhooks/a/b','https://user:password@example.org/api/webhooks/a/b',URL+'?key=x',URL+'/wait']:
            with self.assertRaises(ValueError):
                TracecatConfig(url,'key','ensure',WF,'rev')

class LabelledRepositoryDouble:
    def claim(self,*args,**kwargs): return {'state':'claimed'}
    def issue_create_permit(self,*args,**kwargs): raise ValueError('fenced')
    def record_receipt(self,*args,**kwargs): raise PermissionError('wrong capability')

class BridgeTests(unittest.TestCase):
    def setUp(self):
        app=FastAPI(); app.include_router(build_router(LabelledRepositoryDouble(),'t'*32))
        self.client=TestClient(app)
        self.url='/internal/v1/tracecat/deliveries/11111111-1111-1111-1111-111111111111/claim'
        self.body={'attempt_id':'22222222-2222-2222-2222-222222222222','operation':'ensure','external_key':'test','workflow_id':WF,'workflow_revision':'rev-test'}
    def test_missing_auth_denied(self):
        self.assertEqual(self.client.post(self.url,json=self.body).status_code,401)
    def test_auth_and_exact_schema(self):
        self.assertEqual(self.client.post(self.url,json=self.body,headers={'Authorization':'Bearer '+'t'*32}).status_code,200)
        self.body['arbitrary_url']='https://unapproved.invalid'
        self.assertEqual(self.client.post(self.url,json=self.body,headers={'Authorization':'Bearer '+'t'*32}).status_code,422)
    def test_create_fence_is_not_overridden(self):
        body={'attempt_id':self.body['attempt_id'],'external_key':'test','lookup_complete':True,'matches':[]}
        self.assertEqual(self.client.post(self.url.replace('/claim','/create-permit'),json=body,headers={'Authorization':'Bearer '+'t'*32}).status_code,409)

if __name__=='__main__': unittest.main()

"""Bridge HTTP boundary tests against PostgreSQL and explicit database failure."""
import sys,uuid,os,json
from contextlib import contextmanager
from pathlib import Path
import pytest,psycopg
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).parents[1]))
from app.config import Settings
from app.main import create_app
from test_support import test_settings

@pytest.fixture
def enabled_app():
    settings=test_settings()
    assert settings.bridge_token and len(settings.bridge_token)>=32
    app=create_app(settings)
    return app,settings.bridge_token

def test_enabled_bridge_missing_delivery_is_404_not_503(enabled_app):
    app,token=enabled_app;client=TestClient(app);delivery_id=uuid.uuid4()
    response=client.post(f'/internal/v1/tracecat/deliveries/{delivery_id}/claim',headers={'Authorization':'Bearer '+token},json={
      'attempt_id':str(uuid.uuid4()),'operation':'ensure','external_key':'missing-case-key','workflow_id':'published-test','workflow_revision':'rev-test'})
    assert response.status_code==404,response.text
    assert response.json()['detail']=='NOT_FOUND'
    assert client.get('/health/live').status_code==200

def test_enabled_bridge_auth_schema_and_receipt_boundary(enabled_app):
    app,token=enabled_app;client=TestClient(app);delivery_id=uuid.uuid4();path=f'/internal/v1/tracecat/deliveries/{delivery_id}/claim'
    body={'attempt_id':str(uuid.uuid4()),'operation':'ensure','external_key':'case-key','workflow_id':'published-test','workflow_revision':'rev-test'}
    assert client.post(path,json=body).status_code==401
    assert client.post(path,headers={'Authorization':'Bearer '+token},json={**body,'unexpected':'no'}).status_code==422
    assert client.post(path,headers={'Authorization':'Bearer '+token},json=body).status_code==404
    invalid_receipt={'contract_version':'1.0','receipt_id':'not-a-uuid'}
    response=client.post('/internal/v1/tracecat/receipts',headers={'Authorization':'Bearer '+token},json=invalid_receipt)
    assert response.status_code==422

def test_enabled_bridge_database_error_maps_to_503_without_details(enabled_app,monkeypatch):
    app,token=enabled_app;client=TestClient(app)
    @contextmanager
    def unavailable():
        raise psycopg.OperationalError('synthetic database outage; no credentials')
        yield
    monkeypatch.setattr(app.state.database,'connect',unavailable)
    response=client.post(f'/internal/v1/tracecat/deliveries/{uuid.uuid4()}/claim',headers={'Authorization':'Bearer '+token},json={
      'attempt_id':str(uuid.uuid4()),'operation':'ensure','external_key':'case-key','workflow_id':'published-test','workflow_revision':'rev-test'})
    assert response.status_code==503
    assert response.headers['content-type'].startswith('application/problem+json')
    body=response.json();assert body['code']=='DEPENDENCY_UNAVAILABLE'
    assert 'credentials' not in response.text.lower()

def test_disabled_bridge_is_not_mounted():
    configured=test_settings()
    disabled=Settings(database_url=configured.database_url,worker_database_url=configured.worker_database_url,credentials=configured.credentials,operator=configured.operator,bridge_token='')
    paths=create_app(disabled).openapi()['paths']
    assert not any(path.startswith('/internal/v1/tracecat') for path in paths)

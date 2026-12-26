"""G5 case-sync frozen spec v1.0 acceptance tests against real PostgreSQL.
All remote effects use explicitly labelled test doubles; no fake Tracecat cases."""
import sys,uuid,os,json
from pathlib import Path
from datetime import datetime,timedelta,timezone
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
sys.path.insert(0,str(Path(__file__).parents[1]))
from app.config import Settings
from app.main import create_app
from app.repository import Database,Repository,CaseSyncFacade
from app.worker import Worker
from test_support import test_settings

@pytest.fixture(scope='module',autouse=True)
def isolated_test_database():
    test_settings()

class RecordedClient:
    """Explicit test double: records payloads and returns a configured outcome."""
    def __init__(self,state='workflow_started',execution='labelled-test-execution'):
        self.calls=[];self.state=state;self.execution=execution
    def send(self,payload):
        self.calls.append(payload)
        return type('Outcome',(),{'state':self.state,'workflow_execution_id':self.execution,'error_code':None})()

@pytest.fixture
def env():
    settings=test_settings();db=Database(settings.worker_database_url);app=create_app(settings)
    return settings,db,TestClient(app)

def login(client,settings):
    r=client.post('/api/v1/auth/login',json={'username':settings.operator['username'],'password':settings.operator['password']})
    assert r.status_code==200,r.text
    return {'X-CSRF-Token':r.json()['data']['csrf_token']}

def fresh_alert(db):
    source='replay:g5:'+str(uuid.uuid4());aid=uuid.uuid4();eid=uuid.uuid4();now=datetime.now(timezone.utc)
    provenance={'kind':'synthetic_replay','scenario_id':'G5','run_id':str(uuid.uuid4()),'fixture_version':'1.0'}
    with db.connect() as c:
        c.execute("INSERT INTO soc.events(event_time,event_id,source,source_event_id,event_type,provenance) VALUES (%s,%s,%s,%s,'auth.login',%s)",(now,eid,source,str(eid),Jsonb(provenance)))
        c.execute("INSERT INTO soc.alerts(alert_id,source,rule_id,rule_version,successful_login_event_time,successful_login_event_id,reason,provenance) VALUES (%s,%s,'repeated-login-session-reads','1',%s,%s,%s,%s)",(aid,source,now,eid,Jsonb({'failure_count':5,'read_count':20}),Jsonb(provenance)))
    return aid,source

def configure(db,source,enabled=True):
    """Seed workflow config only in the explicitly configured test database."""
    with db.connect() as c:
        for op in ('ensure','refresh'):
            c.execute("""INSERT INTO soc.tracecat_workflow_config(source,operation,workflow_id,workflow_revision,webhook_url,case_base_url,enabled)
              VALUES (%s,%s,%s,%s,%s,%s,%s)
              ON CONFLICT(source,operation) DO UPDATE SET enabled=EXCLUDED.enabled,case_base_url=EXCLUDED.case_base_url""",
              (source,op,'wf-labelled-test','rev-labelled-1','http://127.0.0.1:9/api/webhooks/wf-labelled-test/key','http://127.0.0.1:9/cases',enabled))

def ensure(client,settings,aid,key=None):
    return client.post(f'/api/v1/alerts/{aid}/case-ensure',headers={**login(client,settings),'Idempotency-Key':key or str(uuid.uuid4())})

def test_g5_1_first_ensure_creates_pending_delivery_202(env):
    _,db,client=env;aid,source=fresh_alert(db);configure(db,source)
    r=ensure(client,test_settings(),aid)
    assert r.status_code==202,r.text
    d=r.json()['data'];assert d['operation']=='ensure' and d['sync_state']=='pending'
    with db.connect() as c:
        row=c.execute('SELECT * FROM soc.tracecat_deliveries WHERE alert_id=%s',(aid,)).fetchone()
        assert row['state']=='pending' and row['operation']=='ensure'

def test_g5_2_duplicate_ensure_same_key_returns_existing(env):
    settings,db,client=env;aid,source=fresh_alert(db);configure(db,source);key=str(uuid.uuid4())
    h=login(client,settings)
    a=client.post(f'/api/v1/alerts/{aid}/case-ensure',headers={**h,'Idempotency-Key':key})
    b=client.post(f'/api/v1/alerts/{aid}/case-ensure',headers={**h,'Idempotency-Key':key})
    assert a.status_code==b.status_code==202 and a.json()['data']==b.json()['data']
    with db.connect() as c:
        assert c.execute('SELECT count(*) AS n FROM soc.tracecat_deliveries WHERE alert_id=%s',(aid,)).fetchone()['n']==1

def test_g5_3_same_key_different_alert_409(env):
    settings,db,client=env;a1,s1=fresh_alert(db);a2,s2=fresh_alert(db);configure(db,s1);configure(db,s2);key=str(uuid.uuid4());h=login(client,settings)
    assert client.post(f'/api/v1/alerts/{a1}/case-ensure',headers={**h,'Idempotency-Key':key}).status_code==202
    r=client.post(f'/api/v1/alerts/{a2}/case-ensure',headers={**h,'Idempotency-Key':key})
    assert r.status_code==409 and r.json()['code']=='IDEMPOTENCY_CONFLICT'

def test_g5_4_refresh_before_ensure_409_and_5_outcome_unknown_blocks(env):
    settings,db,client=env;aid,source=fresh_alert(db);configure(db,source);h=login(client,settings)
    r=client.post(f'/api/v1/alerts/{aid}/case-refresh',headers={**h,'Idempotency-Key':str(uuid.uuid4())})
    assert r.status_code==409 and r.json()['code']=='MAPPING_NOT_FOUND'
    with db.connect() as c:
        c.execute("""INSERT INTO soc.tracecat_deliveries(alert_id,external_key,message_id,state,operation,workflow_id,workflow_revision)
          VALUES (%s,%s,gen_random_uuid(),'outcome_unknown','ensure','wf-labelled-test','rev-labelled-1')""",(aid,'th:'+str(aid)))
    r=ensure(client,settings,aid)
    assert r.status_code==202 and r.json()['data']['sync_state']=='outcome_unknown'
    with db.connect() as c:
        assert c.execute('SELECT count(*) AS n FROM soc.tracecat_deliveries WHERE alert_id=%s',(aid,)).fetchone()['n']==1

def test_g5_6_workflow_execution_populated_and_7_stale_projection(env):
    settings,db,client=env;aid,source=fresh_alert(db);configure(db,source)
    r=ensure(client,settings,aid);assert r.status_code==202
    recorded=RecordedClient();worker=Worker(db,sources=[source],case_client=recorded,settings=settings);worker.drain()
    assert len(recorded.calls)==1
    assert recorded.calls[0]['callback_capability'] and recorded.calls[0]['alert']['alert_id']==str(aid)
    with db.connect() as c:
        row=c.execute('SELECT state,workflow_execution_id FROM soc.tracecat_deliveries WHERE alert_id=%s',(aid,)).fetchone()
        assert row['state']=='workflow_started' and row['workflow_execution_id']=='labelled-test-execution'
        old=datetime.now(timezone.utc)-timedelta(seconds=300)
        c.execute("UPDATE soc.tracecat_deliveries SET state='linked',case_id=%s,projection=%s,observed_at=%s WHERE alert_id=%s",
          ('labelled-case-'+str(aid),Jsonb({'short_id':'LABELLED','status':'open','priority':'medium','severity':'medium','verdict':'suspicious','assignee_id':None,'updated_at':old.isoformat()}),old,aid))
    link=client.get(f'/api/v1/alerts/{aid}/case-link',headers=login(client,settings)).json()['data']
    assert link['sync_state']=='linked' and link['tracecat_case_id']=='labelled-case-'+str(aid)
    assert link['tracecat_case_url'] and '127.0.0.1:9' in link['tracecat_case_url']
    assert link['stale'] is True and link['attempts']==1

def test_g5_6_invalid_capability_denied_by_bridge(env):
    settings,db,client=env;aid,source=fresh_alert(db);configure(db,source);ensure(client,settings,aid)
    with db.connect() as c:
        did=c.execute('SELECT delivery_id FROM soc.tracecat_deliveries WHERE alert_id=%s',(aid,)).fetchone()['delivery_id']
    now=datetime.now(timezone.utc).isoformat()
    receipt={'contract_version':'1.0','receipt_id':str(uuid.uuid4()),'delivery_id':str(did),'attempt_id':str(uuid.uuid4()),'message_id':str(uuid.uuid4()),
      'external_key':'th:'+str(aid),'operation':'ensure','result':'found','workflow_id':'wf-labelled-test','workflow_revision':'rev-labelled-1','observed_at':now,
      'case':{'id':'labelled-case-'+str(uuid.uuid4()),'short_id':'LABELLED','status':'open','priority':'medium','severity':'medium','verdict':'suspicious','updated_at':now,
              'payload_marker':{'contract_version':'1.0','external_key':'th:'+str(aid),'alert_id':str(aid),'run_id':str(uuid.uuid4()),'provenance_kind':'synthetic_replay'}}}
    r=client.post('/internal/v1/tracecat/receipts',headers={'Authorization':'Bearer '+settings.bridge_token,'x-tracecat-callback-capability':'x'*40},json=receipt)
    assert r.status_code==403

def test_g5_case_link_missing_delivery_null_state_not_503(env):
    settings,db,client=env;aid,source=fresh_alert(db)
    link=client.get(f'/api/v1/alerts/{aid}/case-link',headers=login(client,settings))
    assert link.status_code==200 and link.json()['data']['sync_state'] is None

def test_g5_refresh_after_link_dispatches_and_reconciling_blocks(env):
    settings,db,client=env;aid,source=fresh_alert(db);configure(db,source);ensure(client,settings,aid)
    # Drain the ensure job first so no stale ensure dispatch survives state mutation.
    Worker(db,sources=[source],case_client=RecordedClient(),settings=settings).drain()
    with db.connect() as c:
        c.execute("UPDATE soc.tracecat_deliveries SET state='linked',case_id=%s,projection=%s,observed_at=now() WHERE alert_id=%s",
          ('labelled-case-'+str(aid),Jsonb({'short_id':'LABELLED','status':'open'}),aid))
    r=client.post(f'/api/v1/alerts/{aid}/case-refresh',headers={**login(client,settings),'Idempotency-Key':str(uuid.uuid4())})
    assert r.status_code==202 and r.json()['data']['operation']=='refresh'
    recorded=RecordedClient();Worker(db,sources=[source],case_client=recorded,settings=settings).drain()
    # Stale ensure jobs from other tests may share the replay:g5 prefix; drain only this alert's dispatch.
    assert any(call['operation']=='refresh' and call['prior_case_id']=='labelled-case-'+str(aid) for call in recorded.calls)
    # Frozen states must reject refresh with the exact reconciliation code.
    with db.connect() as c:c.execute("UPDATE soc.tracecat_deliveries SET state='reconciling' WHERE alert_id=%s",(aid,))
    r=client.post(f'/api/v1/alerts/{aid}/case-refresh',headers={**login(client,settings),'Idempotency-Key':str(uuid.uuid4())})
    assert r.status_code==409 and r.json()['code']=='RECONCILIATION_REQUIRED'

def test_g5_integration_unavailable_without_config_503(env):
    settings,db,client=env;aid,source=fresh_alert(db)
    r=ensure(client,settings,aid)
    assert r.status_code==503 and r.json()['code']=='DEPENDENCY_UNAVAILABLE'

"""Real PostgreSQL integration tests; require an explicitly isolated test database."""
import copy,json,os,sys,uuid
from pathlib import Path
from datetime import datetime,timedelta,timezone
import pytest,psycopg
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import Settings
from app.main import create_app
from app.repository import Database,Repository,QueryFacade
from app.worker import Worker
from app.fixtures import fixture
from app.rules import evaluate,materialize
from postgres_test_config import TestConfigurationError,require_integration_config

try:
    _test_db=require_integration_config()
except TestConfigurationError as exc:
    pytest.fail(f"Unsafe PostgreSQL integration-test configuration: {exc}",pytrace=False)
if _test_db is None:
    pytest.skip("PostgreSQL integration tests require TH_TEST_DATABASE_URL",allow_module_level=True)

# Credentials are test-only and never sourced from runtime config.
_credentials=json.loads(os.environ.get("TH_TEST_CREDENTIALS_JSON","{}"))
_operator=json.loads(os.environ.get("TH_TEST_OPERATOR_JSON","{}"))
if not _credentials or not _operator:
    pytest.fail("PostgreSQL integration tests require explicit TH_TEST_CREDENTIALS_JSON and TH_TEST_OPERATOR_JSON",pytrace=False)

class RedactedTokens(dict):
    def __repr__(self):return '<scoped credentials redacted>'

class RedactedEnvironment(tuple):
    def __repr__(self):return '<PostgreSQL test environment: credentials redacted>'

@pytest.fixture(scope='module')
def environment():
    settings=Settings(database_url=_test_db['url'],worker_database_url=_test_db['url'],credentials=_credentials,operator=_operator,config_path='<explicit-test-environment>')
    db=Database(_test_db['url'])
    client=TestClient(create_app(settings));tokens={v['role']:k for k,v in settings.credentials.items()}
    return RedactedEnvironment((settings,db,client,RedactedTokens(tokens)))


def headers(tokens,role='operator',key=None):
    result={'Authorization':'Bearer '+tokens[role]}
    if key:result['Idempotency-Key']=key
    return result

def ingest(client,tokens,records,key=None):
    return client.post('/api/v1/ingest/batches',headers=headers(tokens,key=key or str(uuid.uuid4())),json={'schema_version':'1.0','batch_id':str(uuid.uuid4()),'records':records})

def test_test_database_roles_and_audit_immutability(environment):
    _,db,_,_=environment
    with db.connect() as c:
        row=c.execute('SELECT rolsuper,rolcreatedb,rolcreaterole FROM pg_roles WHERE rolname=current_user').fetchone()
        assert not any(row.values())
        for command in ("UPDATE soc.audit SET caller='tampered'","DELETE FROM soc.audit","INSERT INTO soc.audit(event_name,caller) VALUES ('bad','bad')"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():c.execute(command)

def test_auth_intake_scope_and_disabled_capabilities(environment):
    settings,db,client,tokens=environment
    assert client.get('/health/live').status_code==200
    assert client.get('/health/ready').status_code==401
    response=client.get('/health/ready',headers=headers(tokens));assert response.status_code==200
    assert response.json()['data']['capabilities']['model'] is False
    record=fixture('A',uuid.uuid4())[0][0]
    assert ingest(client,tokens,[record]).status_code==200
    assert client.post('/api/v1/ingest/batches',headers=headers(tokens,'reader',str(uuid.uuid4())),json={'schema_version':'1.0','batch_id':str(uuid.uuid4()),'records':[record]}).status_code==403
    assert client.post('/api/v1/ingest/batches',headers=headers(tokens,'intake',str(uuid.uuid4())),json={'schema_version':'1.0','batch_id':str(uuid.uuid4()),'records':[record]}).status_code==403
    assert client.post('/api/v1/investigations',headers=headers(tokens)).status_code==503
    assert client.post('/api/v1/actions',headers=headers(tokens)).status_code==403
    assert client.post('/api/v1/ingest/batches',headers={**headers(tokens),'Content-Type':'application/json'},content=b' '* (2*1024*1024+1)).status_code==413
    denied=TestClient(create_app(settings))
    assert denied.post('/api/v1/auth/login',json={'username':'wrong','password':'wrong'}).status_code==401

def test_case_proxy_and_scenario_authorization(environment):
    settings,db,client,tokens=environment
    missing=str(uuid.uuid4())
    assert TestClient(create_app(settings)).get('/api/v1/tracecat/cases/'+missing).status_code==401
    assert client.get('/api/v1/tracecat/cases/'+missing,headers=headers(tokens,'reader')).status_code==403
    assert client.get('/api/v1/tracecat/cases/'+missing,headers=headers(tokens)).status_code==404
    assert client.get('/api/v1/tracecat/cases/not-a-uuid',headers=headers(tokens)).status_code==422
    assert client.get('/api/v1/scenario-runs/'+missing,headers=headers(tokens)).status_code==404
    # Isolate linked-case authorization without modifying durable case evidence.
    from contextlib import contextmanager
    class LinkedCaseDatabase:
        @contextmanager
        def connect(self):yield self
        def execute(self,*args):return self
        def fetchall(self):return [{'source':'not-authorized-source'}]
    proxy_app=create_app(settings)
    proxy_app.state.database=LinkedCaseDatabase()
    assert TestClient(proxy_app).get('/api/v1/tracecat/cases/'+missing,headers=headers(tokens)).status_code==404
    with db.connect() as c:
        run=c.execute('SELECT run_id FROM soc.scenario_runs LIMIT 1').fetchone()
    if run:
        from dataclasses import replace
        scoped=replace(settings,credentials={'scope-test-token':{'caller':'scope-test','role':'operator','sources':['unrelated']}})
        limited=TestClient(create_app(scoped))
        assert limited.get('/api/v1/scenario-runs/'+str(run['run_id']),headers={'Authorization':'Bearer scope-test-token'}).status_code==404


def test_dedup_idempotency_and_rejections(environment):
    _,db,client,tokens=environment
    record=fixture('A',uuid.uuid4())[0][0];key=str(uuid.uuid4());bid=str(uuid.uuid4())
    body={'schema_version':'1.0','batch_id':bid,'records':[record]}
    a=client.post('/api/v1/ingest/batches',headers=headers(tokens,key=key),json=body)
    assert a.status_code==200,a.text
    b=client.post('/api/v1/ingest/batches',headers=headers(tokens,key=key),json=body)
    assert a.json()['data']==b.json()['data']
    assert ingest(client,tokens,[record]).json()['data']['duplicates']==1
    changed=copy.deepcopy(body);changed['records'][0]['payload']['changed']=True
    assert client.post('/api/v1/ingest/batches',headers=headers(tokens,key=key),json=changed).status_code==409
    assert ingest(client,tokens,changed['records']).status_code==409
    invalid=copy.deepcopy(record);invalid['payload']={'session_token':'prohibited'}
    receipt=ingest(client,tokens,[{'invalid':True},invalid]).json()['data']
    assert receipt['submitted']==receipt['rejected']==2

def test_session_csrf_and_logout(environment):
    settings,_,_,_=environment;client=TestClient(create_app(settings))
    login=client.post('/api/v1/auth/login',json={'username':settings.operator['username'],'password':settings.operator['password']})
    assert login.status_code==200 and 'HttpOnly' in login.headers['set-cookie']
    assert client.get('/api/v1/auth/me').status_code==200
    assert client.post('/api/v1/auth/logout').status_code==403
    assert client.post('/api/v1/auth/logout',headers={'X-CSRF-Token':login.json()['data']['csrf_token']}).status_code==200
    assert client.get('/api/v1/auth/me').status_code==401

@pytest.mark.parametrize('fixture_id,expected',[('A',1),('B',0),('C',1)])
def test_thousand_event_fixtures_real_worker_and_queries(environment,fixture_id,expected):
    settings,db,client,tokens=environment;run_id=uuid.uuid4();records,manifest=fixture(fixture_id,run_id)
    body={'fixture_id':fixture_id,'fixture_version':'1.0','run_id':str(run_id),'seed':17}
    response=client.post('/api/v1/scenario-runs',headers=headers(tokens,key=str(uuid.uuid4())),json=body)
    assert response.status_code==202,response.text
    worker=Worker(db,sources=[manifest['source']]);worker.drain()
    source=manifest['source'];start=datetime(2026,12,20,11,tzinfo=timezone.utc);end=start+timedelta(hours=3)
    query=QueryFacade(db,[source]);rows,_=query.events([source],start,end,500)
    with db.connect() as c:
        assert c.execute('SELECT count(*) AS n FROM soc.events WHERE source=%s',(source,)).fetchone()['n']==1000
        failed=c.execute("SELECT * FROM soc.jobs WHERE source=%s AND state<>'succeeded'",(source,)).fetchall();assert not failed
    alerts=query.alerts([source],start,end);assert len(alerts)==expected
    for i in range(0,1000,500):
        result=ingest(client,tokens,records[i:i+500]);assert result.status_code==200,result.text
        assert result.json()['data']['duplicates']==500
    if expected:
        alert=alerts[0];assert alert['reason']['read_count']==20
        assert alert['reason']['failure_count']==5
        assert bool(alert['reason']['benign_context'])==(fixture_id=='C')
        assert alert['reason']['automatic_containment'] is False
        ev=alert['evidence_refs'][0];assert query.evidence(ev['event_id'],ev['event_time'])['source']==source
        case=client.get('/api/v1/alerts/'+str(alert['alert_id'])+'/case-link',headers=headers(tokens)).json()['data'];assert case['tracecat_case_id'] is None
    entities=query.entities([source],start,end);assert entities
    from app.models import GraphQuery
    graph=query.graph(GraphQuery.model_validate({'sources':[source],'from':start,'to':end,'max_nodes':2,'max_edges':1}))
    assert len(graph['nodes'])<=2 and len(graph['edges'])<=1
    for edge in graph['edges']:assert edge['evidence_refs']
    assert sum(b['count'] for b in query.timeline([source],start,end,'minute')['buckets'])==1000
    wrong=QueryFacade(db,['unrelated-source'])
    with pytest.raises(PermissionError):wrong.events([source],start,end)
    with pytest.raises(KeyError):wrong.evidence(rows[0]['event_id'],rows[0]['event_time'])
    assert client.get('/api/v1/jobs/'+response.json()['data']['job_id'],headers=headers(tokens)).json()['data']['state']=='succeeded'
    detail=client.get('/api/v1/scenario-runs/'+str(run_id),headers=headers(tokens))
    assert detail.status_code==200
    assert detail.json()['data']['progress']['events_persisted']==1000
    assert detail.json()['data']['progress']['alerts_generated']==len(alerts)

def test_late_arrival_enriches_one_alert_and_strict_time(environment):
    _,db,client,tokens=environment;records,_=fixture('A',uuid.uuid4());pattern=records[:26]
    # Success and reads arrive first; missing failures must not alert.
    assert ingest(client,tokens,pattern[5:]).status_code==200
    Worker(db,sources=[pattern[0]['source']]).drain()
    source=pattern[0]['source'];q=QueryFacade(db,[source]);start=datetime(2026,12,20,11,tzinfo=timezone.utc);end=start+timedelta(hours=3)
    assert not q.alerts([source],start,end)
    assert ingest(client,tokens,list(reversed(pattern[:5]))).status_code==200
    Worker(db,sources=[pattern[0]['source']]).drain();alerts=q.alerts([source],start,end);assert len(alerts)==1
    extra=copy.deepcopy(pattern[-1]);extra['source_event_id']='late-extra';extra['event_time']='2026-12-20T12:01:31+00:00'
    assert ingest(client,tokens,[extra]).status_code==200
    Worker(db,sources=[pattern[0]['source']]).drain();updated=q.alerts([source],start,end)
    assert len(updated)==1 and updated[0]['alert_id']==alerts[0]['alert_id']
    assert updated[0]['reason']['read_count']==21
    equal=copy.deepcopy(pattern);newsource='replay:strict:'+str(uuid.uuid4())
    for r in equal:r['source']=newsource
    equal[-1]['event_time']=equal[5]['event_time']
    assert ingest(client,tokens,equal).status_code==200;Worker(db,sources=[newsource]).drain()
    assert not QueryFacade(db,[newsource]).alerts([newsource],start,end)

def test_expired_worker_lease_recovers_durable_work(environment):
    _,db,client,tokens=environment;record=fixture('B',uuid.uuid4())[0][0]
    assert ingest(client,tokens,[record]).status_code==200
    with db.connect() as c:
        c.execute("UPDATE soc.jobs SET state='running',lease_owner='crashed-test-worker',lease_until=now()-interval '1 minute' WHERE source=%s AND state='queued'",(record['source'],))
    Worker(db,sources=[record['source']]).drain()
    with db.connect() as c:
        assert c.execute('SELECT state FROM soc.jobs WHERE source=%s',(record['source'],)).fetchone()['state']=='succeeded'

"""Real PostgreSQL integration checks for Tracecat durable effect fences; no remote case claims."""
import sys,uuid
from pathlib import Path
from datetime import datetime,timezone
import pytest
import os,json
sys.path.insert(0,str(Path(__file__).parents[1]))
from psycopg.types.json import Jsonb
from app.config import Settings
from app.repository import Database
from app.tracecat_repository import TracecatRepository
from app.auth import digest
from test_support import test_settings

@pytest.fixture(scope='module',autouse=True)
def isolated_test_database():
    test_settings()

@pytest.fixture
def delivery():
    db=Database(test_settings().worker_database_url);rid=uuid.uuid4();eid=uuid.uuid4();aid=uuid.uuid4();did=uuid.uuid4();mid=uuid.uuid4();run_id=uuid.uuid4();now=datetime.now(timezone.utc)
    provenance={'kind':'synthetic_replay','scenario_id':'fence-test','run_id':str(run_id),'fixture_version':'1.0'}
    with db.connect() as c:
        c.execute("INSERT INTO soc.events(event_time,event_id,source,source_event_id,event_type,provenance) VALUES (%s,%s,%s,%s,'auth.login',%s)",(now,eid,'replay:fence:'+str(rid),str(eid),Jsonb(provenance)))
        c.execute("INSERT INTO soc.alerts(alert_id,source,rule_id,rule_version,successful_login_event_time,successful_login_event_id,reason,provenance) VALUES (%s,%s,'test','1',%s,%s,'{}',%s)",(aid,'replay:fence:'+str(rid),now,eid,Jsonb(provenance)))
        c.execute("INSERT INTO soc.tracecat_deliveries(delivery_id,alert_id,external_key,message_id,state,workflow_id,workflow_revision) VALUES (%s,%s,%s,%s,'pending','wf-test','rev-1')",(did,aid,'fence:'+str(rid),mid))
    return db,TracecatRepository(db),str(did),str(aid),str(mid),provenance

def test_nonexpiring_permit_and_reply_callback_race(delivery):
    db,repo,did,aid,mid,p=delivery
    trigger=repo.prepare_dispatch(did);attempt=str(uuid.uuid4())
    with pytest.raises(ValueError):repo.prepare_dispatch(did)
    with pytest.raises(ValueError):repo.claim(did,attempt_id=attempt,operation='ensure',external_key=trigger['external_key'],workflow_id='wrong',workflow_revision='rev-1')
    repo.claim(did,attempt_id=attempt,operation='ensure',external_key=trigger['external_key'],workflow_id='wf-test',workflow_revision='rev-1')
    with pytest.raises(ValueError):repo.issue_create_permit(did,attempt_id=attempt,external_key=trigger['external_key'],lookup_complete=False,matches=[])
    permit=repo.issue_create_permit(did,attempt_id=attempt,external_key=trigger['external_key'],lookup_complete=True,matches=[])
    assert permit['permit_id']
    with pytest.raises(ValueError):repo.issue_create_permit(did,attempt_id=attempt,external_key=trigger['external_key'],lookup_complete=True,matches=[])
    receipt={'contract_version':'1.0','receipt_id':str(uuid.uuid4()),'delivery_id':did,'attempt_id':attempt,'message_id':mid,'external_key':trigger['external_key'],'operation':'ensure','result':'created','workflow_id':'wf-test','workflow_revision':'rev-1','observed_at':datetime.now(timezone.utc).isoformat(),'case':{'id':'labelled-repository-test-'+str(uuid.uuid4()),'payload_marker':{'contract_version':'1.0','external_key':trigger['external_key'],'alert_id':aid,'run_id':p['run_id'],'provenance_kind':p['kind']}}}
    with pytest.raises(PermissionError):repo.record_receipt(receipt,capability='wrong')
    stored=repo.record_receipt(receipt,capability=trigger['callback_capability']);assert stored==receipt
    assert repo.record_receipt(receipt,capability=trigger['callback_capability'])==receipt
    changed={**receipt,'receipt_id':str(uuid.uuid4())}
    with pytest.raises(ValueError):repo.record_receipt(changed,capability=trigger['callback_capability'])
    repo.finish_dispatch(did,state='workflow_started',workflow_execution_id='labelled-test-workflow')
    with db.connect() as c:
        row=c.execute('SELECT state,create_permit_id FROM soc.tracecat_deliveries WHERE delivery_id=%s',(did,)).fetchone()
        assert row['state']=='linked' and str(row['create_permit_id'])==permit['permit_id']

def test_unknown_dispatch_never_resends(delivery):
    db,repo,did,aid,mid,p=delivery
    repo.prepare_dispatch(did)
    repo.finish_dispatch(did,state='outcome_unknown',error_code='TRANSPORT_TIMEOUT')
    with pytest.raises(ValueError):repo.prepare_dispatch(did)
    with pytest.raises(ValueError):repo.claim(did,attempt_id=str(uuid.uuid4()),operation='ensure',external_key='bad',workflow_id='wf-test',workflow_revision='rev-1')

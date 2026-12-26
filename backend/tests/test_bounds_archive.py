"""Additional bounded API checks against actual PostgreSQL."""
import sys,uuid
from pathlib import Path
from datetime import datetime,timezone
sys.path.insert(0,str(Path(__file__).parents[1]))
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from app.config import Settings
from app.main import create_app
from app.repository import Database
from test_support import test_settings

def test_scoped_archive_preserves_evidence_and_immutable_run():
    settings=test_settings();client=TestClient(create_app(settings));db=Database(settings.worker_database_url)
    token=next(k for k,v in settings.credentials.items() if v['role']=='operator');h={'Authorization':'Bearer '+token};run_id=uuid.uuid4();source='replay:archive:'+str(run_id);eid=uuid.uuid4();now=datetime.now(timezone.utc)
    # Insert only a synthetic fixture-owned run through the API role that owns manifests.
    with Database(settings.database_url).connect() as c:
        c.execute("INSERT INTO soc.scenario_runs(run_id,fixture_id,fixture_version,source,seed,manifest) VALUES (%s,'B','1.0',%s,17,'{}')",(run_id,source))
        c.execute("INSERT INTO soc.events(event_time,event_id,source,source_event_id,event_type,provenance) VALUES (%s,%s,%s,%s,'auth.login',%s)",(now,eid,source,str(eid),Jsonb({'kind':'synthetic_replay','scenario_id':'B','run_id':str(run_id),'fixture_version':'1.0'})))
    prefix='/api/v1/scenario-runs/'+str(run_id)
    preview=client.post(prefix+'/reset-preview',headers={**h,'Idempotency-Key':str(uuid.uuid4())})
    assert preview.status_code==200,preview.text
    data=preview.json()['data'];assert data['counts']['events']==1 and data['operation']=='archive_only'
    invalid=client.post(prefix+'/reset',headers={**h,'Idempotency-Key':str(uuid.uuid4())},json={'confirmation_id':str(uuid.uuid4()),'expected_version':'1'})
    assert invalid.status_code==409
    response=client.post(prefix+'/reset',headers={**h,'Idempotency-Key':str(uuid.uuid4())},json={'confirmation_id':data['confirmation_id'],'expected_version':'1'})
    assert response.status_code==202,response.text
    Worker(db,sources=[source]).drain()
    with db.connect() as c:
        assert c.execute('SELECT archived_at FROM soc.scenario_runs WHERE run_id=%s',(run_id,)).fetchone()['archived_at']
        assert c.execute('SELECT count(*) AS n FROM soc.events WHERE source=%s',(source,)).fetchone()['n']==1

def test_graph_limits_and_window_errors_are_explicit():
    settings=test_settings();client=TestClient(create_app(settings));token=next(k for k,v in settings.credentials.items() if v['role']=='operator');h={'Authorization':'Bearer '+token}
    base={'sources':['replay:nonexistent'],'from':'2026-12-20T00:00:00Z','to':'2026-12-21T00:00:00Z'}
    assert client.post('/api/v1/graph/query',headers=h,json={**base,'depth':4}).status_code==422
    assert client.post('/api/v1/graph/query',headers=h,json={**base,'max_nodes':201}).status_code==422
    assert client.post('/api/v1/graph/query',headers=h,json={**base,'to':base['from']}).status_code==422
    assert client.post('/api/v1/graph/query',headers=h,json={**base,'sources':['production']}).status_code==403
    empty=client.post('/api/v1/graph/query',headers=h,json=base)
    assert empty.status_code==200 and empty.json()['data']['nodes']==[]

"""Durable PostgreSQL worker; leases recover idempotent derivation after crashes."""
import argparse,time,uuid
from datetime import timedelta
from psycopg.types.json import Jsonb
from .config import Settings
from .repository import Database,Repository,normalize
from .rules import materialize,evaluate
from .fixtures import fixture

class Worker:
    def __init__(self,database,worker_id=None,sources=None,case_client=None,settings=None):
        self.db=database;self.worker_id=worker_id or str(uuid.uuid4());self.repo=Repository(database);self.sources=sources
        self.case_client=case_client;self.settings=settings
    def claim(self):
        with self.db.connect() as c:
            c.execute("INSERT INTO soc.worker_status(worker_id,state) VALUES (%s,'running') ON CONFLICT(worker_id) DO UPDATE SET observed_at=now(),state='running'",(self.worker_id,))
            return c.execute('''UPDATE soc.jobs SET state='running',attempts=attempts+1,lease_owner=%s,lease_until=now()+interval '60 seconds',updated_at=now()
            WHERE job_id=(SELECT job_id FROM soc.jobs WHERE available_at<=now() AND (%s::text[] IS NULL OR source=ANY(%s)) AND (state='queued' OR (state='running' AND lease_until<now())) ORDER BY created_at,job_id FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING *''',(self.worker_id,self.sources,self.sources)).fetchone()
    def once(self):
        job=self.claim()
        if not job:return False
        try:
            with self.db.connect() as c:
                locked=c.execute("SELECT * FROM soc.jobs WHERE job_id=%s AND lease_owner=%s AND state='running' FOR UPDATE",(job['job_id'],self.worker_id)).fetchone()
                if not locked:return True
                if job['kind']=='derive':
                    e=c.execute('SELECT * FROM soc.events WHERE event_time=%s AND event_id=%s',(job['payload']['event_time'],job['payload']['event_id'])).fetchone()
                    materialize(c,e)
                    if e['event_type'] in ('auth.login','file.read','export.authorized'):evaluate(c,e)
                    result={'materialized':1}
                elif job['kind']=='scenario':
                    p=job['payload'];records,manifest=fixture(p['fixture_id'],p['run_id'],p['seed'])
                    totals={'generated':len(records),'submitted':0,'accepted_new':0,'duplicates':0,'rejected':0}
                    for i in range(0,len(records),500):
                        receipt=self.repo.ingest(c,records[i:i+500],'scenario-worker',uuid.uuid5(uuid.NAMESPACE_URL,str(p['run_id'])+str(i)),lambda s:s==job['source'])
                        for key in ('submitted','accepted_new','duplicates','rejected'):totals[key]+=receipt[key]
                    result={**totals,'manifest':manifest,'derivation_state':'queued'}
                elif job['kind']=='case_dispatch':
                    # Spec 4: prepare inside an active transaction, dispatch outside it.
                    p=job['payload']
                    with self.db.connect() as tx:
                        envelope=self.repo.prepare_dispatch(tx,uuid.UUID(p['alert_id']),p['operation'])
                    if self.case_client is not None:
                        outcome=self.case_client.send({k:v for k,v in envelope.items() if k!='webhook_url'})
                    else:
                        from .integrations.tracecat import TracecatConfig,TracecatWebhookClient,build_dispatch_payload
                        from urllib.parse import urlparse, urlunparse
                        from urllib.parse import urlparse, urlunparse
                        settings=self.settings or Settings.load()
                        configured_key=settings.tracecat_webhook_key
                        if not configured_key:
                            raise ValueError('Tracecat webhook API key is not configured')
                        # Keep the webhook path/secret from the authoritative DB mapping,
                        # but route through the internal API base supplied to this container.
                        base=urlparse(settings.tracecat_api_url)
                        target=urlparse(envelope['webhook_url'])
                        if base.hostname in {'api','127.0.0.1','localhost'}:
                            target=target._replace(scheme=base.scheme,netloc=base.netloc)
                        webhook_url=urlunparse(target)
                        cfg=TracecatConfig(webhook_url=webhook_url,webhook_key=configured_key,
                          operation=envelope['operation'],workflow_id=envelope['workflow_id'],
                          workflow_revision=envelope['workflow_revision'],enabled=True)
                        raw={k:v for k,v in envelope.items() if k!='webhook_url'}
                        payload={'contract_version':raw['contract_version'],'operation':raw['operation'],
                          'message_id':raw['message_id'],'delivery_id':raw['delivery_id'],'attempt_id':raw['attempt_id'],
                          'alert_id':raw['alert']['alert_id'],'external_key':raw['external_key'],
                          'callback_capability':raw['callback_capability'],'scenario_id':raw['alert']['scenario_id'],
                          'run_id':raw['alert']['run_id'],'provenance_kind':raw['alert']['provenance_kind'],
                          'rule':raw['alert']['rule'],'summary':raw['alert']['summary'],
                          'evidence_refs':raw['alert']['evidence_refs'],'known_case_id':raw['prior_case_id']}
                        outcome=TracecatWebhookClient(cfg).send(build_dispatch_payload(payload,raw['operation']))
                    with self.db.connect() as tx:
                        self.repo.finish_case_dispatch(tx,envelope['delivery_id'],envelope['attempt_id'],
                          {'state':outcome.state,'workflow_execution_id':outcome.workflow_execution_id,
                           'error_code':outcome.error_code,'error_detail':outcome.error_code})
                    result={'delivery_id':envelope['delivery_id'],'dispatch_state':outcome.state}
                elif job['kind']=='case_reconcile':
                    p=job['payload']
                    with self.db.connect() as tx:
                        tx.execute("UPDATE soc.tracecat_deliveries SET state='reconciling',updated_at=now() WHERE delivery_id=%s AND state IN ('outcome_unknown','workflow_started','awaiting_receipt')",(p['delivery_id'],))
                    result={'delivery_id':p['delivery_id'],'operation':'reconcile','state':'reconciling'}
                elif job['kind']=='archive':
                    c.execute('UPDATE soc.scenario_runs SET archived_at=COALESCE(archived_at,now()) WHERE run_id=%s AND source=%s',(job['payload']['run_id'],job['source']))
                    result={'operation':'archive_only','retained_evidence':True,'run_id':job['payload']['run_id']}
                else:raise ValueError('Unsupported job kind')
                c.execute("UPDATE soc.jobs SET state='succeeded',result=%s,lease_until=NULL,updated_at=now() WHERE job_id=%s AND lease_owner=%s",(Jsonb(normalize(result)),job['job_id'],self.worker_id))
                self.repo.audit(c,'detection.completed' if job['kind']=='derive' else 'scenario.completed','worker',job['source'],result)
        except Exception as exc:
            with self.db.connect() as c:
                c.execute("UPDATE soc.jobs SET state=%s,error_code=%s,available_at=now()+interval '2 seconds',lease_until=NULL,updated_at=now() WHERE job_id=%s AND lease_owner=%s",('failed' if job['attempts']>=5 else 'queued',type(exc).__name__,job['job_id'],self.worker_id))
            if job['attempts']>=5:
                return True
            if job.get('kind')=='case_dispatch':
                return True
            raise
        return True
    def drain(self,max_jobs=20000):
        count=0
        while count<max_jobs and self.once():count+=1
        return count

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--drain',action='store_true');args=parser.parse_args()
    worker=Worker(Database(Settings.load().worker_database_url))
    if args.drain: print(f'Completed {worker.drain()} durable jobs');return
    while True:
        if not worker.once():time.sleep(1)
if __name__=='__main__':main()

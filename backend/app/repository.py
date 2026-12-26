"""PostgreSQL repositories. Event identity always uses the composite locator."""
import base64,hashlib,json,secrets
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from uuid import uuid4

CASE_STATES={'pending','workflow_started','awaiting_receipt','linked','outcome_unknown','reconciling','conflict','blocked'}
FROZEN_CASE_STATES={'outcome_unknown','reconciling','blocked','conflict'}
class IntegrationUnavailable(Exception): pass

def capability_verifier(capability):
    return hashlib.sha256(capability.encode()).hexdigest()
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from threading import Lock
_POOLS={};_POOL_LOCK=Lock()
from .models import EventInput

def normalize(value):
    return json.loads(json.dumps(value,default=str,sort_keys=True))
def fingerprint(value):
    return hashlib.sha256(json.dumps(normalize(value),sort_keys=True,separators=(',',':')).encode()).hexdigest()
def locator(event):
    return {'event_time':event['event_time'],'event_id':event['event_id']}

class Database:
    def __init__(self,url):
        self.url=url
        with _POOL_LOCK:
            if url not in _POOLS:
                _POOLS[url]=ConnectionPool(url,min_size=0,max_size=4,timeout=5,kwargs={'row_factory':dict_row,'connect_timeout':3},open=True)
            self._pool=_POOLS[url]
    @contextmanager
    def connect(self):
        with self._pool.connection() as conn:
            yield conn

class Repository:
    def __init__(self,database): self.db=database

    def audit(self,conn,event_name,caller,source=None,detail=None,request_id=None):
        conn.execute('INSERT INTO soc.audit(event_name,caller,source,detail,request_id) VALUES (%s,%s,%s,%s,%s)',(event_name,caller,source,Jsonb(normalize(detail or {})),request_id))

    def idempotent(self,caller,route,key,body,operation):
        fp=fingerprint(body)
        with self.db.connect() as c:
            c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(caller+route+key,))
            prior=c.execute('SELECT * FROM soc.idempotency WHERE caller=%s AND route=%s AND key=%s',(caller,route,key)).fetchone()
            if prior:
                if prior['fingerprint']!=fp: raise ValueError('IDEMPOTENCY_CONFLICT')
                return prior['response']
            result=normalize(operation(c))
            c.execute('INSERT INTO soc.idempotency(caller,route,key,fingerprint,response) VALUES (%s,%s,%s,%s,%s)',(caller,route,key,fp,Jsonb(result)))
            return result

    def ingest(self,c,records,caller,batch_id,allowed):
        receipt={'batch_id':str(batch_id),'submitted':len(records),'accepted_new':0,'duplicates':0,'rejected':0,'rejections':[],'evidence_refs':[]}
        for index,raw in enumerate(records):
            try:
                event=EventInput.model_validate(raw)
            except Exception:
                receipt['rejected']+=1;receipt['rejections'].append({'index':index,'code':'VALIDATION_FAILED'});continue
            if not allowed(event.source): raise PermissionError('Source not authorized')
            data=event.model_dump(mode='json');fp=fingerprint(data)
            c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,1))',(event.source+':'+event.source_event_id,))
            old=c.execute('SELECT * FROM soc.ingest_keys WHERE source=%s AND source_event_id=%s',(event.source,event.source_event_id)).fetchone()
            if old:
                if old['fingerprint']!=fp: raise ValueError('EVENT_IDENTITY_CONFLICT')
                receipt['duplicates']+=1;receipt['evidence_refs'].append(locator(old));continue
            eid=uuid4()
            c.execute('INSERT INTO soc.ingest_keys(source,source_event_id,fingerprint,event_time,event_id) VALUES (%s,%s,%s,%s,%s)',(event.source,event.source_event_id,fp,event.event_time,eid))
            c.execute('''INSERT INTO soc.events(event_time,event_id,source,source_event_id,event_type,principal_id,session_id,payload,schema_version,parser_version,provenance,original,outcome,application_id,object_id)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(event.event_time,eid,event.source,event.source_event_id,event.event_type,event.principal.external_id if event.principal else None,event.session.external_id if event.session else None,Jsonb(event.payload),event.schema_version,event.parser_version,Jsonb(data['provenance']),Jsonb(data),event.outcome,event.application.external_id if event.application else None,event.object.external_id if event.object else None))
            c.execute('INSERT INTO soc.jobs(kind,source,payload,logical_key) VALUES (%s,%s,%s,%s)',('derive',event.source,Jsonb({'event_time':str(event.event_time),'event_id':str(eid)}),'derive:'+str(eid)))
            receipt['accepted_new']+=1;receipt['evidence_refs'].append({'event_time':event.event_time,'event_id':eid})
        self.audit(c,'ingest.accepted',caller,detail={k:v for k,v in receipt.items() if k!='evidence_refs'})
        c.execute('INSERT INTO soc.ingest_batches(batch_id,caller,receipt) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',(batch_id,caller,Jsonb(normalize(receipt))))
        return receipt

    def case_bundle(self,conn,alert_id,allowed):
        """Return scoped alert summary for case dispatch, or KeyError/PermissionError."""
        alert=conn.execute('SELECT * FROM soc.alerts WHERE alert_id=%s',(alert_id,)).fetchone()
        if not alert:raise KeyError('Alert not found')
        if not allowed(alert['source']):raise PermissionError('Source not authorized')
        refs=conn.execute('SELECT event_time,event_id FROM soc.alert_evidence WHERE alert_id=%s ORDER BY event_time,event_id LIMIT 100',(alert_id,)).fetchall()
        p=alert['provenance']
        return {'alert':{'alert_id':str(alert['alert_id']),'source':alert['source'],'rule':{'id':alert['rule_id'],'version':alert['rule_version']},
                'reason':alert['reason'],'summary':('[SANDBOX]' if p.get('kind')=='sandbox_observed' else '[SYNTHETIC]')+' repeated login and session reads require investigation',
                'scenario_id':p.get('scenario_id'),'run_id':p.get('run_id'),'provenance_kind':p.get('kind'),'evidence_refs':refs},
                'source':alert['source']}

    def prepare_dispatch(self,conn,alert_id,operation):
        """Frozen spec 4: atomic dispatch preparation within an active transaction."""
        if operation not in ('ensure','refresh'):raise ValueError('Unsupported operation')
        bundle=self.case_bundle(conn,alert_id,lambda _:True);source=bundle['source']
        config=conn.execute('''SELECT * FROM soc.tracecat_workflow_config
            WHERE operation=%s AND enabled
              AND (source=%s OR source='*' OR %s LIKE source||':'||'%%' OR (right(source,1)='*' AND %s LIKE left(source,length(source)-1)||'%%'))
            ORDER BY (source=%s) DESC, length(source) DESC LIMIT 1''',(operation,source,source,source,source)).fetchone()
        if not config:raise PermissionError('Source not configured for Tracecat')
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,4))',('case:'+str(alert_id),))
        row=conn.execute('SELECT * FROM soc.tracecat_deliveries WHERE alert_id=%s FOR UPDATE',(alert_id,)).fetchone()
        prior_case=row['case_id'] if row else None;state=row['state'] if row else None
        if operation=='ensure':
            if state in ('outcome_unknown','reconciling','blocked','conflict'):
                raise ValueError('CASE_STATE_FROZEN')
            if row and row['operation']!='ensure':raise ValueError('WRONG_OPERATION')
        else:
            if not row or state!='linked' or not row['case_id']:
                raise ValueError('MAPPING_NOT_FOUND' if not row or not row['case_id'] else 'RECONCILIATION_REQUIRED')
        capability=secrets.token_urlsafe(32)
        attempt_id=uuid4();message_id=uuid4();external_key='th:'+str(alert_id)
        if not row:
            row=conn.execute('''INSERT INTO soc.tracecat_deliveries(alert_id,external_key,message_id,state,operation,workflow_id,workflow_revision)
              VALUES (%s,%s,%s,'pending',%s,%s,%s) RETURNING *''',(alert_id,external_key,message_id,operation,config['workflow_id'],config['workflow_revision'])).fetchone()
        conn.execute('''UPDATE soc.tracecat_deliveries SET state='pending',attempt_id=%s,message_id=%s,attempts=attempts+1,
          last_attempt_at=now(),next_attempt_at=now()+interval '1 second',callback_hash=%s,workflow_id=%s,workflow_revision=%s,
          error_code=NULL,error_detail=NULL,updated_at=now() WHERE delivery_id=%s''',
          (attempt_id,message_id,capability_verifier(capability),config['workflow_id'],config['workflow_revision'],row['delivery_id']))
        env={'contract_version':'1.0','delivery_id':str(row['delivery_id']),'message_id':str(message_id),'attempt_id':str(attempt_id),
          'external_key':external_key,'operation':operation,'workflow_id':config['workflow_id'],'workflow_revision':config['workflow_revision'],
          'webhook_url':config['webhook_url'],'callback_capability':capability,'alert':bundle['alert'],'prior_case_id':prior_case,
          'can_create':operation=='ensure','sync_state':'pending'}
        return env

    def case_ensure(self,conn,alert_id,caller,request_id):
        """Frozen spec 1: idempotent ensure; never creates a second delivery or blind retry."""
        self.case_bundle(conn,alert_id,lambda _:True)
        self.audit(conn,'case.sync_attempted',caller,detail={'alert_id':str(alert_id),'operation':'ensure'},request_id=request_id)
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,4))',('case:'+str(alert_id),))
        row=conn.execute('SELECT * FROM soc.tracecat_deliveries WHERE alert_id=%s FOR UPDATE',(alert_id,)).fetchone()
        if not row or (row['state']=='blocked' and not row['workflow_id']):
            cfg=conn.execute("""SELECT * FROM soc.tracecat_workflow_config
              WHERE operation='ensure' AND enabled
                AND (source=(SELECT source FROM soc.alerts WHERE alert_id=%s) OR source='*'
                     OR (SELECT source FROM soc.alerts WHERE alert_id=%s) LIKE source||':'||'%%'
                     OR (right(source,1)='*' AND (SELECT source FROM soc.alerts WHERE alert_id=%s) LIKE left(source,length(source)-1)||'%%'))
              ORDER BY (source=(SELECT source FROM soc.alerts WHERE alert_id=%s)) DESC, length(source) DESC LIMIT 1""",(alert_id,alert_id,alert_id,alert_id)).fetchone()
            if not cfg:raise IntegrationUnavailable('Tracecat integration unavailable')
            if not row:
                row=conn.execute("""INSERT INTO soc.tracecat_deliveries(alert_id,external_key,message_id,state,operation,workflow_id,workflow_revision)
                  VALUES (%s,%s,gen_random_uuid(),'pending','ensure',%s,%s) RETURNING *""",(alert_id,'th:'+str(alert_id),cfg['workflow_id'],cfg['workflow_revision'])).fetchone()
            else:
                row=conn.execute("""UPDATE soc.tracecat_deliveries SET state='pending',operation='ensure',workflow_id=%s,workflow_revision=%s,
                  error_code=NULL,error_detail=NULL,updated_at=now() WHERE delivery_id=%s RETURNING *""",(cfg['workflow_id'],cfg['workflow_revision'],row['delivery_id'])).fetchone()
            job=conn.execute("INSERT INTO soc.jobs(kind,source,payload,logical_key) VALUES ('case_dispatch',(SELECT source FROM soc.alerts WHERE alert_id=%s),%s,%s) RETURNING job_id",
              (alert_id,Jsonb({'alert_id':str(alert_id),'delivery_id':str(row['delivery_id']),'operation':'ensure'}),'case-ensure:'+str(alert_id))).fetchone()
        else:
            job=None
        return {'job_id':str(job['job_id']) if job else None,'delivery_id':str(row['delivery_id']),'alert_id':str(alert_id),'sync_state':row['state'],'created_at':row['created_at'],'operation':'ensure'}

    def case_refresh(self,conn,alert_id,caller,request_id):
        """Frozen spec 2: refresh requires a linked delivery with known case."""
        self.case_bundle(conn,alert_id,lambda _:True)
        self.audit(conn,'case.sync_attempted',caller,detail={'alert_id':str(alert_id),'operation':'refresh'},request_id=request_id)
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,4))',('case:'+str(alert_id),))
        row=conn.execute('SELECT * FROM soc.tracecat_deliveries WHERE alert_id=%s FOR UPDATE',(alert_id,)).fetchone()
        if not row or not row['case_id']:raise ValueError('MAPPING_NOT_FOUND')
        if row['state'] in FROZEN_CASE_STATES:raise ValueError('RECONCILIATION_REQUIRED')
        if row['state']!='linked':raise ValueError('MAPPING_NOT_FOUND')
        cfg=conn.execute("""SELECT * FROM soc.tracecat_workflow_config
          WHERE operation='refresh' AND enabled
            AND (source=(SELECT source FROM soc.alerts WHERE alert_id=%s) OR source='*'
                 OR (SELECT source FROM soc.alerts WHERE alert_id=%s) LIKE source||':%'
                 OR (right(source,1)='*' AND (SELECT source FROM soc.alerts WHERE alert_id=%s) LIKE left(source,length(source)-1)||'%'))
          ORDER BY (source=(SELECT source FROM soc.alerts WHERE alert_id=%s)) DESC, length(source) DESC LIMIT 1""",(alert_id,alert_id,alert_id,alert_id)).fetchone()
        if not cfg:raise IntegrationUnavailable('Tracecat integration unavailable')
        job=conn.execute("INSERT INTO soc.jobs(kind,source,payload,logical_key) VALUES ('case_dispatch',(SELECT source FROM soc.alerts WHERE alert_id=%s),%s,%s) ON CONFLICT(logical_key) DO NOTHING RETURNING job_id",
          (alert_id,Jsonb({'alert_id':str(alert_id),'delivery_id':str(row['delivery_id']),'operation':'refresh'}),'case-refresh:'+str(alert_id)+':'+str(row['attempts']))).fetchone()
        if not job:job=conn.execute("SELECT job_id FROM soc.jobs WHERE logical_key=%s",('case-refresh:'+str(alert_id)+':'+str(row['attempts']),)).fetchone()
        return {'job_id':str(job['job_id']),'delivery_id':str(row['delivery_id']),'alert_id':str(alert_id),'sync_state':row['state'],'created_at':row['created_at'],'operation':'refresh'}

    def finish_case_dispatch(self,conn,delivery_id,attempt_id,result):
        """Persist transport outcome in its own transaction; no blind retry."""
        row=conn.execute('SELECT * FROM soc.tracecat_deliveries WHERE delivery_id=%s FOR UPDATE',(delivery_id,)).fetchone()
        if not row or str(row['attempt_id'])!=attempt_id:raise ValueError('Dispatch attempt mismatch')
        state=result.get('state')
        if state not in ('workflow_started','awaiting_receipt','outcome_unknown','blocked'):raise ValueError('Unsafe dispatch result')
        if row['state'] in ('linked','conflict','quarantined'):return
        conn.execute('''UPDATE soc.tracecat_deliveries SET state=%s,workflow_execution_id=COALESCE(%s,workflow_execution_id),
          error_code=%s,error_detail=%s,updated_at=now() WHERE delivery_id=%s''',
          (state,result.get('workflow_execution_id'),result.get('error_code'),result.get('error_detail'),delivery_id))

class CaseSyncFacade:
    """Read-only case-link projection with safe, trusted case URL construction."""
    def __init__(self,database,sources,case_base_url=''):
        self.db=database;self.sources=sources;self.case_base_url=case_base_url.rstrip('/')
    def _safe_url(self,case_id,short_id):
        if not self.case_base_url:return None
        from urllib.parse import urlparse
        parsed=urlparse(self.case_base_url)
        if parsed.scheme not in ('http','https') or not parsed.hostname:return None
        if parsed.username or parsed.password or parsed.query or parsed.fragment:return None
        if parsed.scheme=='http' and parsed.hostname not in ('127.0.0.1','localhost','::1'):return None
        return self.case_base_url+'/'+str(case_id)
    def link(self,alert_id):
        alert=QueryFacade(self.db,self.sources).alert(alert_id)
        with self.db.connect() as c:
            row=c.execute('SELECT * FROM soc.tracecat_deliveries WHERE alert_id=%s',(alert_id,)).fetchone()
            cfg=c.execute("""SELECT case_base_url FROM soc.tracecat_workflow_config
              WHERE (source=%s OR source='*' OR %s LIKE source||':%' OR (right(source,1)='*' AND %s LIKE left(source,length(source)-1)||'%'))
              AND case_base_url IS NOT NULL
              ORDER BY (source=%s) DESC, length(source) DESC LIMIT 1""",(alert['source'],alert['source'],alert['source'],alert['source'])).fetchone()
        if cfg and cfg['case_base_url']:self.case_base_url=cfg['case_base_url'].rstrip('/')
        if not row:
            return {'alert_id':str(alert_id),'sync_state':None,'tracecat_case_id':None,'tracecat_case_short_id':None,'tracecat_case_url':None,
              'projection':None,'observed_at':None,'stale':True,'delivery_id':None,'workflow_id':None,'workflow_revision':None,
              'workflow_execution_id':None,'last_attempt_at':None,'attempts':0,'can_retry':True,'error_code':None,'error_detail':None}
        p=row['projection'] or {}
        observed=row['observed_at'];stale=not observed or (datetime.now(timezone.utc)-observed)>timedelta(seconds=60)
        return {'alert_id':str(alert_id),'sync_state':row['state'],'tracecat_case_id':row['case_id'],'tracecat_case_short_id':p.get('short_id'),
          'tracecat_case_url':self._safe_url(row['case_id'],p.get('short_id')) if row['case_id'] else None,
          'projection':{k:p.get(k) for k in ('status','priority','severity','verdict','assignee_id','updated_at')} if p else None,
          'observed_at':observed,'stale':bool(stale),'delivery_id':str(row['delivery_id']),'workflow_id':row['workflow_id'],
          'workflow_revision':row['workflow_revision'],'workflow_execution_id':row['workflow_execution_id'],'last_attempt_at':row['last_attempt_at'],
          'attempts':row['attempts'],'can_retry':row['state'] not in ('blocked','conflict','outcome_unknown','reconciling') and row['attempts']<5,
          'error_code':row['error_code'],'error_detail':row['error_detail']}

class QueryFacade:
    """Read-only bounded investigation facade; does not expose arbitrary SQL or writes."""
    def __init__(self,database,sources): self._db=database;self.sources=sources
    def allowed(self,source):
        return any(source==s or (s.endswith('*') and source.startswith(s[:-1])) for s in self.sources)
    def scope(self,sources):
        if not sources or len(sources)>10 or not all(self.allowed(s) for s in sources): raise PermissionError('Source not authorized')
    @staticmethod
    def bounds(start,end):
        if start.tzinfo is None or end.tzinfo is None or start>=end: raise ValueError('Invalid UTC interval')
        if end-start>timedelta(days=31): raise ValueError('Query range exceeds 31 days')
    def events(self,sources,start,end,limit=100,cursor=None,event_types=None,principal=None,session=None):
        self.scope(sources);self.bounds(start,end)
        terms=['source=ANY(%s)','event_time >= %s','event_time < %s'];args=[sources,start,end]
        if event_types: terms.append('event_type=ANY(%s)');args.append(event_types)
        if principal:terms.append('principal_id=%s');args.append(principal)
        if session:terms.append('session_id=%s');args.append(session)
        if cursor:
            try:
                value=json.loads(base64.urlsafe_b64decode(cursor.encode()))
                terms.append('(event_time,event_id)>(%s::timestamptz,%s::uuid)');args.extend(value)
            except Exception:raise ValueError('Invalid cursor')
        args.append(limit+1)
        with self._db.connect() as c:
            rows=c.execute('SELECT event_time,event_id,ingested_at,source,source_event_id,event_type,principal_id,session_id,provenance,outcome FROM soc.events WHERE '+' AND '.join(terms)+' ORDER BY event_time,event_id LIMIT %s',args).fetchall()
        next_cursor=None
        if len(rows)>limit:
            rows=rows[:limit];next_cursor=base64.urlsafe_b64encode(json.dumps([str(rows[-1]['event_time']),str(rows[-1]['event_id'])]).encode()).decode()
        return rows,next_cursor
    def evidence(self,event_id,event_time):
        with self._db.connect() as c:
            row=c.execute('SELECT * FROM soc.events WHERE event_time=%s AND event_id=%s',(event_time,event_id)).fetchone()
        if not row or not self.allowed(row['source']):raise KeyError('Evidence not found')
        return {**(row['original'] or {}),'event_time':row['event_time'],'event_id':row['event_id'],'ingested_at':row['ingested_at'],'provenance':row['provenance'],'source':row['source']}
    def alerts(self,sources,start,end,limit=100,alert_id=None):
        self.scope(sources);self.bounds(start,end)
        with self._db.connect() as c:
            args=[sources,start,end];where='source=ANY(%s) AND successful_login_event_time >= %s AND successful_login_event_time < %s'
            if alert_id:where+=' AND alert_id=%s';args.append(alert_id)
            args.append(limit)
            rows=c.execute('SELECT * FROM soc.alerts WHERE '+where+' ORDER BY created_at DESC,alert_id LIMIT %s',args).fetchall()
            for row in rows:
                row['evidence_refs']=c.execute('SELECT event_time,event_id FROM soc.alert_evidence WHERE alert_id=%s ORDER BY event_time,event_id',(row['alert_id'],)).fetchall()
        return rows
    def alert(self,alert_id):
        with self._db.connect() as c:
            row=c.execute('SELECT * FROM soc.alerts WHERE alert_id=%s',(alert_id,)).fetchone()
            if not row or not self.allowed(row['source']):raise KeyError('Alert not found')
            row['evidence_refs']=c.execute('SELECT event_time,event_id FROM soc.alert_evidence WHERE alert_id=%s ORDER BY event_time,event_id',(alert_id,)).fetchall()
        return row
    def entities(self,sources,start,end,limit=200):
        self.scope(sources);self.bounds(start,end)
        with self._db.connect() as c:
            return c.execute('''SELECT DISTINCT n.* FROM soc.entities n JOIN soc.relations r ON n.entity_id IN (r.source_entity,r.target_entity)
            JOIN soc.relation_evidence re USING(relation_id) JOIN soc.events e USING(event_time,event_id)
            WHERE n.source=ANY(%s) AND e.event_time >= %s AND e.event_time < %s ORDER BY n.entity_id LIMIT %s''',(sources,start,end,limit)).fetchall()
    def timeline(self,sources,start,end,interval):
        self.scope(sources);self.bounds(start,end)
        if interval not in ('minute','hour'):raise ValueError('Unsupported interval')
        with self._db.connect() as c:
            rows=c.execute("SELECT date_trunc(%s,event_time) AS start, count(*) AS count, provenance->>'kind' AS provenance_kind FROM soc.events WHERE source=ANY(%s) AND event_time >= %s AND event_time < %s GROUP BY 1,3 ORDER BY 1,3 LIMIT 5000",(interval,sources,start,end)).fetchall()
        return {'buckets':rows,'applied_bounds':{'from':start,'to':end,'sources':sources,'interval':interval}}
    def graph(self,q):
        self.scope(q.sources);self.bounds(q.from_time,q.to)
        with self._db.connect() as c:
            root_ids=list(q.roots)
            if root_ids:
                count=c.execute('SELECT count(*) AS n FROM soc.entities WHERE entity_id=ANY(%s) AND source=ANY(%s)',(root_ids,q.sources)).fetchone()['n']
                if count!=len(set(root_ids)):raise KeyError('Graph root not found')
            else:
                root_ids=[r['entity_id'] for r in c.execute('SELECT entity_id FROM soc.entities WHERE source=ANY(%s) ORDER BY entity_id LIMIT 10',(q.sources,)).fetchall()]
            nodes={};edges={};frontier=set(root_ids);reasons=[]
            for _ in range(q.depth):
                if not frontier:break
                rows=c.execute('''SELECT DISTINCT r.* FROM soc.relations r JOIN soc.entities s ON s.entity_id=r.source_entity JOIN soc.entities t ON t.entity_id=r.target_entity
                JOIN soc.relation_evidence re USING(relation_id) JOIN soc.events e USING(event_time,event_id)
                WHERE s.source=ANY(%s) AND t.source=ANY(%s) AND e.source=ANY(%s) AND e.event_time >= %s AND e.event_time < %s
                AND r.assertion_type=ANY(%s) AND (r.source_entity=ANY(%s) OR r.target_entity=ANY(%s)) ORDER BY r.relation_id LIMIT %s''',(q.sources,q.sources,q.sources,q.from_time,q.to,q.assertion_types,list(frontier),list(frontier),q.max_edges+1)).fetchall()
                following=set()
                for row in rows:
                    if row['relation_id'] in edges:continue
                    new={row['source_entity'],row['target_entity']}-set(nodes)
                    if len(edges)>=q.max_edges:reasons.append('max_edges');break
                    if len(nodes)+len(new)>q.max_nodes:reasons.append('max_nodes');continue
                    for node in c.execute('SELECT * FROM soc.entities WHERE entity_id=ANY(%s)',(list(new),)).fetchall():nodes[node['entity_id']]=node
                    row['evidence_refs']=c.execute('SELECT re.event_time,re.event_id FROM soc.relation_evidence re JOIN soc.events e USING(event_time,event_id) WHERE relation_id=%s AND e.source=ANY(%s) AND re.event_time >= %s AND re.event_time < %s ORDER BY re.event_time,re.event_id LIMIT 500',(row['relation_id'],q.sources,q.from_time,q.to)).fetchall()
                    edges[row['relation_id']]=row;following.update(new)
                frontier=following
            refs={str(ref['event_time'])+str(ref['event_id']):ref for edge in edges.values() for ref in edge['evidence_refs']}
            return {'nodes':list(nodes.values()),'edges':list(edges.values()),'evidence_refs':list(refs.values()),'truncated':bool(reasons),'truncation_reasons':sorted(set(reasons)),'applied_bounds':q.model_dump(mode='json',by_alias=True)}

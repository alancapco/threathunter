"""Loopback-only evidence-first application factory."""
import json,secrets,uuid,hashlib
from datetime import datetime,timezone,timedelta
from typing import Annotated
from pathlib import Path
from fastapi import FastAPI,Request,Response,Depends,Query,Header,HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg import Error as DatabaseError
from psycopg.types.json import Jsonb
from .config import Settings
from .repository import Database,Repository,QueryFacade,CaseSyncFacade,IntegrationUnavailable,normalize
from .models import IngestBatch,ScenarioRequest,GraphQuery,LoginRequest,ResetRequest
from .auth import authenticate,allowed,require,digest,verify_action_password,action_feature_enabled,require_action_feature,authenticate_action
from .action_models import ActionLogin,ActionRequestCreate,ActionDecision
from .fixtures import fixture
from .llm_client import OpenAICompatibleClient,LLMUnavailable,configured as llm_configured
from .sandbox_control import SandboxControlClient,SandboxControlError

PREFIX='/api/v1'

def create_app(settings=None,integration_router=None):
    settings=settings or Settings.load()
    app=FastAPI(title='Capco ThreatHunter',version='1.0.0',openapi_url='/api/openapi.json',docs_url='/api/docs',redoc_url=None)
    app.state.settings=settings;app.state.database=Database(settings.database_url)
    # P2 connections are deliberately separate from the legacy API connection.
    # Missing configuration leaves P2 fail-closed.
    app.state.action_auth_database=None;app.state.action_database=None
    if action_feature_enabled(settings):
        app.state.action_auth_database=Database(settings.action_auth_database_url)
        app.state.action_database=Database(settings.action_database_url)
    repo=Repository(app.state.database)
    
    # Initialize Tracecat integration if bridge_token is configured
    if settings.bridge_token and len(settings.bridge_token) >= 32 and not integration_router:
        from .tracecat_repository import TracecatRepository
        from .integrations.tracecat import build_router
        tracecat_repo = TracecatRepository(app.state.database)
        integration_router = build_router(tracecat_repo, settings.bridge_token)
    def envelope(request,data,next_cursor=None):
        return {'request_id':request.state.request_id,'data':jsonable_encoder(data),'next_cursor':next_cursor}
    def problem(request,status,code,detail):
        return JSONResponse({'type':'about:blank','title':code.replace('_',' ').title(),'status':status,'code':code,'detail':detail,'request_id':getattr(request.state,'request_id',str(uuid.uuid4()))},status_code=status,media_type='application/problem+json')
    @app.middleware('http')
    async def safety(request,call_next):
        request.state.request_id=str(uuid.uuid4())
        if request.headers.get('content-length','').isdigit() and int(request.headers['content-length'])>2*1024*1024:return problem(request,413,'LIMIT_EXCEEDED','Request exceeds 2 MiB')
        if request.method in ('POST','PUT','PATCH'):
            chunks=[];size=0
            async for chunk in request.stream():
                size+=len(chunk)
                if size>2*1024*1024:return problem(request,413,'LIMIT_EXCEEDED','Request exceeds 2 MiB')
                chunks.append(chunk)
            request._body=b''.join(chunks)
        response=await call_next(request)
        response.headers['X-Request-ID']=request.state.request_id;response.headers['Cache-Control']='no-store';response.headers['X-Content-Type-Options']='nosniff'
        return response
    @app.exception_handler(PermissionError)
    async def denied(request,exc):
        code='UNAUTHENTICATED' if str(exc)=='UNAUTHENTICATED' else 'FORBIDDEN'
        return problem(request,401 if code=='UNAUTHENTICATED' else 403,code,'Authentication required' if code=='UNAUTHENTICATED' else 'Access denied')
    @app.exception_handler(KeyError)
    async def missing(request,exc):return problem(request,404,'NOT_FOUND','Resource not found')
    @app.exception_handler(ValueError)
    async def conflict(request,exc):
        code=str(exc) if str(exc) in ('IDEMPOTENCY_CONFLICT','EVENT_IDENTITY_CONFLICT') else 'VALIDATION_FAILED'
        return problem(request,409 if code.endswith('CONFLICT') else 422,code,'Conflicting immutable identity' if code.endswith('CONFLICT') else 'Invalid query or request')
    @app.exception_handler(RequestValidationError)
    async def validation(request,exc):return problem(request,422,'VALIDATION_FAILED','Request does not match the published schema')
    @app.exception_handler(DatabaseError)
    async def database_error(request,exc):return problem(request,503,'DEPENDENCY_UNAVAILABLE','PostgreSQL operation unavailable')
    @app.exception_handler(IntegrationUnavailable)
    async def integration_unavailable(request,exc):return problem(request,503,'DEPENDENCY_UNAVAILABLE','Tracecat integration unavailable')
    @app.exception_handler(HTTPException)
    async def http_error(request,exc):
        code={503:'DEPENDENCY_UNAVAILABLE',429:'RATE_LIMITED',409:'VERSION_CONFLICT'}.get(exc.status_code,'ACTION_NOT_ALLOWED')
        if exc.status_code==409 and str(exc.detail) in ('MAPPING_NOT_FOUND','RECONCILIATION_REQUIRED','IDEMPOTENCY_CONFLICT'):code=str(exc.detail)
        return problem(request,exc.status_code,code,str(exc.detail))
    def query(identity):return QueryFacade(app.state.database,identity['sources'])
    def idem(key):
        if not key or len(key)>200:raise ValueError('Idempotency-Key required')
        return key
    @app.get('/health/live')
    def live(request:Request):return envelope(request,{'state':'live','component':'threathunter-api'})
    @app.get('/health/ready')
    def ready(request:Request,identity=Depends(authenticate)):
        with app.state.database.connect() as c:
            role=c.execute('SELECT current_user AS role,now() AS checked_at').fetchone()
            heartbeat=c.execute('SELECT max(observed_at) AS last_success_at FROM soc.worker_status').fetchone()['last_success_at']
            queue=c.execute("SELECT state,count(*) AS count FROM soc.jobs GROUP BY state").fetchall()
        now=datetime.now(timezone.utc);fresh=heartbeat is not None and now-heartbeat<timedelta(seconds=60)
        # Check Tracecat availability (use container DNS name)
        tracecat_ok=False;tracecat_reason='Tracecat API URL is not configured'
        try:
            import urllib.request
            if settings.tracecat_api_url:
                with urllib.request.urlopen(settings.tracecat_api_url.rstrip('/')+'/api/health',timeout=2) as r:
                    tracecat_ok=r.status==200
                    tracecat_reason=None if tracecat_ok else 'Tracecat API returned non-200'
        except Exception as e:
            tracecat_reason=f'Tracecat API unreachable: {type(e).__name__}'
        model_ok=llm_configured(settings)
        data={'state':'ready' if fresh else 'degraded','mode':'single-operator-local-lab','checked_at':now,'dependencies':[
        {'id':'postgresql','state':'ready','last_success_at':role['checked_at'],'reason':None},
        {'id':'intake','state':'ready','last_success_at':None,'reason':'Durable PostgreSQL intake available; no collector liveness inferred'},
        {'id':'detector','state':'ready' if fresh else 'stale','last_success_at':heartbeat,'reason':None if fresh else 'Worker heartbeat absent or older than 60 seconds (MVP: optional)'},
        {'id':'tracecat','state':'ready' if tracecat_ok else 'unavailable','last_success_at':now if tracecat_ok else None,'reason':tracecat_reason},
        {'id':'sandbox','state':'ready' if settings.sandbox_control_url and settings.sandbox_ca_cert and settings.sandbox_client_cert and settings.sandbox_client_key else 'unavailable','last_success_at':None,'reason':None if settings.sandbox_control_url and settings.sandbox_ca_cert and settings.sandbox_client_cert and settings.sandbox_client_key else 'Sandbox control URL/token not configured'},
        {'id':'model','state':'ready' if model_ok else 'disabled','last_success_at':now if model_ok else None,'reason':None if model_ok else 'Model configuration and inference have not been independently verified'}],
        'capabilities':{'intake':True,'deterministic_detection':True,'tracecat':tracecat_ok,'model':model_ok,'response':bool(settings.sandbox_control_url and settings.sandbox_ca_cert and settings.sandbox_client_cert and settings.sandbox_client_key)},'queue':queue}
        return envelope(request,data)
    @app.post(PREFIX+'/auth/login')
    def login(request:Request,response:Response,body:LoginRequest):
        op=settings.operator;client_ref=digest(request.client.host if request.client else 'unknown')
        ok=secrets.compare_digest(body.username,op['username']) and secrets.compare_digest(body.password,op['password'])
        with app.state.database.connect() as c:
            c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,3))',(client_ref,))
            failures=c.execute("SELECT count(*) AS n FROM soc.login_attempts WHERE client_ref=%s AND attempted_at>now()-interval '15 minutes' AND NOT succeeded",(client_ref,)).fetchone()['n']
            if failures>=10:raise HTTPException(429,'Local login temporarily rate limited')
            c.execute('INSERT INTO soc.login_attempts(client_ref,succeeded) VALUES (%s,%s)',(client_ref,ok))
        if not ok:raise PermissionError('UNAUTHENTICATED')
        return create_operator_session(request,response,settings)
    def create_operator_session(request:Request,response:Response,settings,auto_signed_in=False):
        token=secrets.token_urlsafe(36);csrf=secrets.token_urlsafe(36)
        op=settings.operator
        with app.state.database.connect() as c:
            c.execute('INSERT INTO soc.sessions(session_hash,caller,role,sources,csrf_hash,expires_at) VALUES (%s,%s,%s,%s,%s,%s)',(digest(token),'local-operator','operator',Jsonb(op['sources']),digest(csrf),datetime.now(timezone.utc)+timedelta(hours=8)))
        response.set_cookie('th_session',token,httponly=True,samesite='strict',max_age=28800,secure=False,path='/')
        response.set_cookie('th_csrf',csrf,httponly=False,samesite='strict',max_age=28800,secure=False,path='/')
        return envelope(request,{'caller':'local-operator','role':'operator','sources':op['sources'],'csrf_token':csrf,'mode':'single-operator-local-lab','auto_signed_in':auto_signed_in})
    @app.post(PREFIX+'/auth/auto-signin')
    def auto_signin(request:Request,response:Response):
        client_host=request.client.host if request.client else ''
        if not settings.auto_signin:
            raise PermissionError('FORBIDDEN')
        return create_operator_session(request,response,settings,auto_signed_in=True)
    @app.get(PREFIX+'/auth/me')
    def me(request:Request,identity=Depends(authenticate)):return envelope(request,{k:v for k,v in identity.items() if k!='auth_kind'})
    @app.post(PREFIX+'/auth/logout')
    def logout(request:Request,response:Response,identity=Depends(authenticate)):
        if request.cookies.get('th_session'):
            with app.state.database.connect() as c:c.execute('DELETE FROM soc.sessions WHERE session_hash=%s',(digest(request.cookies['th_session']),))
        response.delete_cookie('th_session',path='/');response.delete_cookie('th_csrf',path='/');return envelope(request,{'logged_out':True})

    def action_hash(body):
        """Server canonicalization: callers cannot choose a stored request hash."""
        payload={'action_type':body.action_type,'target':body.target,'evidence':body.evidence,
                 'expected_revision':body.expected_revision,'expires_at':body.expires_at.astimezone(timezone.utc).isoformat(),
                 'idempotency_key':body.idempotency_key}
        return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()

    def action_source(identity,target):
        source=target.get('source') if isinstance(target,dict) else None
        if not isinstance(source,str) or source not in identity['sources']:raise PermissionError('FORBIDDEN')
        return source

    @app.post(PREFIX+'/action-auth/login')
    def action_login(request:Request,response:Response,body:ActionLogin):
        require_action_feature(request)
        # th_auth connection is only permitted to call the reviewed lookup function.
        with app.state.action_auth_database.connect() as c:
            row=c.execute('SELECT * FROM soc.action_auth_lookup(%s)',(body.username,)).fetchone()
        if not row or not row['enabled'] or row['role'] not in ('requester','approver') or not verify_action_password(body.password,row['password_hash']):raise PermissionError('UNAUTHENTICATED')
        token=secrets.token_urlsafe(36);csrf=secrets.token_urlsafe(36);session_hash=digest(token)
        expires=datetime.now(timezone.utc)+timedelta(minutes=30)
        # The authorized action connection creates a binding through a SECURITY DEFINER function.
        with app.state.action_database.connect() as c:
            c.execute('SELECT soc.action_session_create(%s,%s,%s,%s)',(row['identity_id'],session_hash,digest(csrf),expires))
        response.set_cookie('th_action_session',token,httponly=True,samesite='strict',max_age=1800,secure=False,path='/')
        return envelope(request,{'role':row['role'],'sources':row['source_scope'],'csrf_token':csrf,'expires_at':expires})

    @app.post(PREFIX+'/action-auth/logout')
    def action_logout(request:Request,response:Response,identity=Depends(authenticate_action)):
        with app.state.action_database.connect() as c:c.execute('SELECT soc.action_session_revoke(%s)',(identity['session_hash'],))
        response.delete_cookie('th_action_session',path='/');return envelope(request,{'logged_out':True})

    @app.post(PREFIX+'/action-requests')
    def action_submit(request:Request,body:ActionRequestCreate,identity=Depends(authenticate_action)):
        if identity['role']!='requester':raise PermissionError('FORBIDDEN')
        action_source(identity,body.target)
        request_hash=action_hash(body)
        with app.state.action_database.connect() as c:
            c.execute("SELECT set_config('soc.action_session_hash',%s,true)",(identity['session_hash'],))
            row=c.execute('SELECT soc.action_submit(%s,%s,%s,%s,%s,%s,%s) AS request_id',(body.action_type,Jsonb(body.target),Jsonb(body.evidence),body.expected_revision,request_hash,body.expires_at,body.idempotency_key)).fetchone()
        return envelope(request,{'request_id':str(row['request_id']),'status':'pending_approval'})

    @app.get(PREFIX+'/action-requests/{request_id}')
    def action_request(request:Request,request_id:uuid.UUID,identity=Depends(authenticate_action)):
        with app.state.action_database.connect() as c:
            c.execute("SELECT set_config('soc.action_session_hash',%s,true)",(identity['session_hash'],))
            row=c.execute('SELECT * FROM soc.action_request_projection(%s)',(request_id,)).fetchone()
        if not row:raise HTTPException(404,'Action request not found')
        return envelope(request,row)

    @app.post(PREFIX+'/action-requests/{request_id}/decision')
    def action_decision(request:Request,request_id:uuid.UUID,body:ActionDecision,identity=Depends(authenticate_action)):
        if identity['role']!='approver':raise PermissionError('FORBIDDEN')
        with app.state.action_database.connect() as c:
            c.execute("SELECT set_config('soc.action_session_hash',%s,true)",(identity['session_hash'],))
            request_row=c.execute('SELECT * FROM soc.action_request_projection(%s)',(request_id,)).fetchone()
            if not request_row:raise HTTPException(404,'Action request not found')
            action_source(identity,request_row['target'])
            row=c.execute('SELECT soc.action_decide(%s,%s,%s,%s) AS status',(request_id,body.decision=='approve',body.reason,body.expected_revision)).fetchone()
        # This is only an immutable approval projection; it never invokes revoke/executor logic.
        return envelope(request,{'request_id':str(request_id),'status':row['status']})
    @app.post(PREFIX+'/action-requests/{request_id}/execute')
    def action_execute(request:Request,request_id:uuid.UUID,identity=Depends(authenticate_action)):
        if identity['role']!='approver':raise PermissionError('FORBIDDEN')
        with app.state.action_database.connect() as c:
            c.execute("SELECT set_config('soc.action_session_hash',%s,true)",(identity['session_hash'],))
            row=c.execute("SELECT * FROM soc.action_request_projection(%s)",(request_id,)).fetchone()
            if not row or row['status']!='approved':raise HTTPException(409,'Action is not approved')
            if row.get('execution_state')!='not_started':raise HTTPException(409,'Action already has an execution outcome; use recovery')
            target=row['target'];source=target.get('source');session_ref=target.get('session_ref');scope=target.get('scope')
            if not all(isinstance(x,str) and x for x in (source,session_ref,scope)):raise HTTPException(422,'Sandbox target is incomplete')
            if not allowed(identity,source):raise HTTPException(404,'Action request not found')
            claimed=c.execute("UPDATE soc.action_requests SET execution_state='running' WHERE request_id=%s AND status='approved' AND execution_state='not_started' RETURNING request_id",(request_id,)).fetchone()
            if not claimed:raise HTTPException(409,'Action execution already claimed')
        try:
            result=SandboxControlClient(settings.sandbox_control_url,settings.sandbox_ca_cert,settings.sandbox_client_cert,settings.sandbox_client_key).revoke(session_ref,scope)
            state='verified' if result.state=='revoked' else 'unknown';receipt={'session_ref':result.session_ref,'state':result.state,'scope':scope,'source':source}
        except SandboxControlError as exc:
            state='unknown';receipt={'error_code':'outcome_unknown','detail':str(exc),'session_ref':session_ref,'scope':scope,'source':source}
        with app.state.action_database.connect() as c:
            c.execute("UPDATE soc.action_requests SET execution_state=%s,execution_receipt=%s,executed_at=now(),verified_at=CASE WHEN %s='verified' THEN now() ELSE NULL END WHERE request_id=%s",(state,Jsonb(receipt),state,request_id))
        return envelope(request,{'request_id':str(request_id),'execution_state':state,'receipt':receipt})
    @app.post(PREFIX+'/action-requests/{request_id}/recover')
    def action_recover(request:Request,request_id:uuid.UUID,identity=Depends(authenticate_action)):
        if identity['role']!='approver':raise PermissionError('FORBIDDEN')
        with app.state.action_database.connect() as c:
            c.execute("SELECT set_config('soc.action_session_hash',%s,true)",(identity['session_hash'],))
            row=c.execute("SELECT * FROM soc.action_request_projection(%s)",(request_id,)).fetchone()
            if not row:raise HTTPException(404,'Action request not found')
            if row.get('execution_state') not in ('unknown','running'):raise HTTPException(409,'Action does not need recovery')
            target=row['target'];session_ref=target.get('session_ref');scope=target.get('scope')
            if not isinstance(session_ref,str) or not isinstance(scope,str):raise HTTPException(422,'Sandbox target is incomplete')
            if row['status']!='approved':raise HTTPException(409,'Action is not approved')
            if not allowed(identity,scope if isinstance(scope,str) else ''):raise HTTPException(404,'Action request not found')
            claimed=c.execute("UPDATE soc.action_requests SET execution_state='running' WHERE request_id=%s AND status='approved' AND execution_state IN ('unknown','running') RETURNING request_id",(request_id,)).fetchone()
            if not claimed:raise HTTPException(409,'Recovery already claimed')
        try:
            result=SandboxControlClient(settings.sandbox_control_url,settings.sandbox_ca_cert,settings.sandbox_client_cert,settings.sandbox_client_key).status(session_ref,scope)
            state='verified' if result.state=='revoked' else ('recovered' if result.state in ('active','expired') else 'unknown')
            receipt={'session_ref':result.session_ref,'state':result.state,'scope':scope,'recovered':True}
        except SandboxControlError as exc:
            state='unknown';receipt={'error_code':'outcome_unknown','detail':str(exc),'session_ref':session_ref,'scope':scope}
        with app.state.action_database.connect() as c:
            c.execute("UPDATE soc.action_requests SET execution_state=%s,execution_receipt=%s,recovered_at=now(),verified_at=CASE WHEN %s='verified' THEN now() ELSE verified_at END WHERE request_id=%s",(state,Jsonb(receipt),state,request_id))
        return envelope(request,{'request_id':str(request_id),'execution_state':state,'receipt':receipt})

    def ingest(request:Request,body:IngestBatch,identity=Depends(authenticate),idempotency_key:str|None=Header(default=None)):
        require(identity,'intake','operator')
        return envelope(request,repo.idempotent(identity['caller'],'ingest/batches',idem(idempotency_key),body.model_dump(mode='json'),lambda c:repo.ingest(c,body.records,identity['caller'],body.batch_id,lambda source:allowed(identity,source))))
    @app.post(PREFIX+'/scenario-runs',status_code=202)
    def scenario(request:Request,body:ScenarioRequest,identity=Depends(authenticate),idempotency_key:str|None=Header(default=None)):
        require(identity,'operator');records,manifest=fixture(body.fixture_id,body.run_id,body.seed)
        if not allowed(identity,manifest['source']):raise PermissionError('FORBIDDEN')
        def operation(c):
            old=c.execute('SELECT * FROM soc.scenario_runs WHERE run_id=%s',(body.run_id,)).fetchone()
            if old:
                if old['fixture_id']!=body.fixture_id or old['seed']!=body.seed:raise ValueError('IDEMPOTENCY_CONFLICT')
                return {'job_id':old['job_id'],'run_id':body.run_id,'manifest':old['manifest'],'source':old['source']}
            job=c.execute("INSERT INTO soc.jobs(kind,source,payload,logical_key) VALUES ('scenario',%s,%s,%s) RETURNING job_id",(manifest['source'],Jsonb(body.model_dump(mode='json')),'scenario:'+str(body.run_id))).fetchone()
            c.execute('INSERT INTO soc.scenario_runs(run_id,fixture_id,fixture_version,source,seed,job_id,manifest) VALUES (%s,%s,%s,%s,%s,%s,%s)',(body.run_id,body.fixture_id,body.fixture_version,manifest['source'],body.seed,job['job_id'],Jsonb(manifest)))
            repo.audit(c,'scenario.started',identity['caller'],manifest['source'],{'run_id':str(body.run_id)})
            return {'job_id':job['job_id'],'run_id':body.run_id,'manifest':manifest,'source':manifest['source']}
        return envelope(request,repo.idempotent(identity['caller'],'scenario-runs',idem(idempotency_key),body.model_dump(mode='json'),operation))
    @app.get(PREFIX+'/scenario-runs')
    def scenarios(request:Request,identity=Depends(authenticate)):
        with app.state.database.connect() as c:rows=c.execute('SELECT * FROM soc.scenario_runs ORDER BY created_at DESC LIMIT 100').fetchall()
        return envelope(request,[r for r in rows if allowed(identity,r['source'])])
    @app.get(PREFIX+'/scenario-runs/{run_id}')
    def scenario_detail(request:Request,run_id:uuid.UUID,identity=Depends(authenticate)):
        with app.state.database.connect() as c:
            run=c.execute('SELECT * FROM soc.scenario_runs WHERE run_id=%s',(run_id,)).fetchone()
            if not run or not allowed(identity,run['source']):raise HTTPException(404,'Run not found')
            job=c.execute('SELECT state,created_at,updated_at,error_code,result,attempts FROM soc.jobs WHERE job_id=%s',(run['job_id'],)).fetchone()
            if not job:raise HTTPException(503,'Run job unavailable')
            counts=c.execute('SELECT count(*) AS events FROM soc.events WHERE source=%s',(run['source'],)).fetchone()
            alerts=c.execute('SELECT count(*) AS alerts FROM soc.alerts WHERE source=%s',(run['source'],)).fetchone()
            progress={'state':job['state'],'events_persisted':counts['events'],'alerts_generated':alerts['alerts'],'complete':job['state']=='succeeded'}
            return envelope(request,{**run,'progress':progress,'job_state':job['state'],'job_created_at':job['created_at'],'job_updated_at':job['updated_at'],'job_error_code':job['error_code'],'job_attempts':job['attempts'],'job_result':job['result']})
    def run_scope(c,run_id,identity):
        run=c.execute('SELECT * FROM soc.scenario_runs WHERE run_id=%s',(run_id,)).fetchone()
        if not run or not allowed(identity,run['source']):raise KeyError('run')
        counts=c.execute('''SELECT (SELECT count(*) FROM soc.events WHERE source=%s) AS events,
         (SELECT count(*) FROM soc.alerts WHERE source=%s) AS alerts,
         (SELECT count(*) FROM soc.jobs WHERE source=%s AND state IN ('queued','running')) AS active_jobs''',(run['source'],run['source'],run['source'])).fetchone()
        return run,counts
    @app.post(PREFIX+'/scenario-runs/{run_id}/reset-preview')
    def reset_preview(request:Request,run_id:uuid.UUID,identity=Depends(authenticate),idempotency_key:str|None=Header(default=None)):
        require(identity,'operator')
        def operation(c):
            run,counts=run_scope(c,run_id,identity)
            if counts['active_jobs']:raise HTTPException(409,'Finalize pending run work before archive preview')
            confirmation=uuid.uuid4();expires=datetime.now(timezone.utc)+timedelta(minutes=5)
            from .repository import fingerprint
            scope={'run_id':str(run_id),'source':run['source'],'counts':counts,'version':'1'}
            c.execute('INSERT INTO soc.reset_confirmations(confirmation_id,run_id,caller,scope_fingerprint,expires_at) VALUES (%s,%s,%s,%s,%s)',(confirmation,run_id,identity['caller'],fingerprint(scope),expires))
            return {**scope,'confirmation_id':str(confirmation),'expires_at':expires,'operation':'archive_only','retained_evidence':True,'reason':'All evidence, audit, and case links retained; new replay requires a new run ID'}
        return envelope(request,repo.idempotent(identity['caller'],'reset-preview/'+str(run_id),idem(idempotency_key),{},operation))
    @app.post(PREFIX+'/scenario-runs/{run_id}/reset',status_code=202)
    def reset(request:Request,run_id:uuid.UUID,body:ResetRequest,identity=Depends(authenticate),idempotency_key:str|None=Header(default=None)):
        require(identity,'operator')
        def operation(c):
            from .repository import fingerprint
            run,counts=run_scope(c,run_id,identity)
            confirmation=c.execute('SELECT * FROM soc.reset_confirmations WHERE confirmation_id=%s AND run_id=%s AND caller=%s AND expires_at>now()',(body.confirmation_id,run_id,identity['caller'])).fetchone()
            scope={'run_id':str(run_id),'source':run['source'],'counts':counts,'version':body.expected_version}
            if not confirmation or counts['active_jobs'] or confirmation['scope_fingerprint']!=fingerprint(scope):raise HTTPException(409,'Confirmation expired or run scope changed')
            job=c.execute("INSERT INTO soc.jobs(kind,source,payload,logical_key) VALUES ('archive',%s,%s,%s) ON CONFLICT(logical_key) DO NOTHING RETURNING job_id",(run['source'],Jsonb({'run_id':str(run_id)}),'archive:'+str(run_id))).fetchone()
            if not job:job=c.execute('SELECT job_id FROM soc.jobs WHERE logical_key=%s',('archive:'+str(run_id),)).fetchone()
            return {'job_id':job['job_id'],'run_id':str(run_id),'operation':'archive_only','retained_evidence':True}
        return envelope(request,repo.idempotent(identity['caller'],'reset/'+str(run_id),idem(idempotency_key),body.model_dump(mode='json'),operation))
    @app.get(PREFIX+'/jobs/{job_id}')
    def job(request:Request,job_id:uuid.UUID,identity=Depends(authenticate)):
        with app.state.database.connect() as c:row=c.execute('SELECT * FROM soc.jobs WHERE job_id=%s',(job_id,)).fetchone()
        if not row or not allowed(identity,row['source']):raise KeyError('job')
        return envelope(request,{k:v for k,v in row.items() if k not in ('lease_owner',)})
    @app.get(PREFIX+'/events')
    def events(request:Request,source:list[str]=Query(...),from_time:datetime=Query(alias='from'),to:datetime=Query(...),limit:int=Query(100,ge=1,le=500),cursor:str|None=None,event_type:list[str]|None=Query(None),principal:str|None=None,session:str|None=None,identity=Depends(authenticate)):
        rows,next_cursor=query(identity).events(source,from_time,to,limit,cursor,event_type,principal,session)
        return envelope(request,rows,next_cursor)
    @app.get(PREFIX+'/evidence/{event_id}')
    def evidence(request:Request,event_id:uuid.UUID,event_time:datetime,identity=Depends(authenticate)):
        result=query(identity).evidence(event_id,event_time)
        with app.state.database.connect() as c:repo.audit(c,'evidence.opened',identity['caller'],result['source'],{'event_id':str(event_id),'event_time':str(event_time)},request.state.request_id)
        return envelope(request,result)
    @app.get(PREFIX+'/alerts')
    def alerts(request:Request,source:list[str]=Query(...),from_time:datetime=Query(alias='from'),to:datetime=Query(...),limit:int=Query(100,ge=1,le=500),identity=Depends(authenticate)):
        return envelope(request,query(identity).alerts(source,from_time,to,limit))
    @app.get(PREFIX+'/alerts/{alert_id}')
    def alert(request:Request,alert_id:uuid.UUID,identity=Depends(authenticate)):return envelope(request,query(identity).alert(alert_id))
    def case_key(value):
        if not value:raise ValueError('Idempotency-Key required')
        try:uuid.UUID(value)
        except (ValueError,AttributeError):raise ValueError('Idempotency-Key must be a UUID')
        if len(value)>200:raise ValueError('Idempotency-Key too long')
        return value
    def case_ensure_common(request,alert_id,identity,key,operation):
        query(identity).alert(alert_id)
        method=repo.case_ensure if operation=='ensure' else repo.case_refresh
        def action(c):
            try:return method(c,alert_id,identity['caller'],request.state.request_id)
            except ValueError as exc:
                if str(exc) in ('MAPPING_NOT_FOUND','RECONCILIATION_REQUIRED','CASE_STATE_FROZEN','WRONG_OPERATION'):
                    raise HTTPException(409,str(exc)) from None
                raise
        return envelope(request,repo.idempotent(identity['caller'],'case-'+operation,case_key(key),{'alert_id':str(alert_id)},action))
    @app.post(PREFIX+'/alerts/{alert_id}/case-ensure',status_code=202)
    def case_ensure(request:Request,alert_id:uuid.UUID,identity=Depends(authenticate),idempotency_key:str|None=Header(default=None)):
        return case_ensure_common(request,alert_id,identity,idempotency_key,'ensure')
    @app.post(PREFIX+'/alerts/{alert_id}/case-refresh',status_code=202)
    def case_refresh(request:Request,alert_id:uuid.UUID,identity=Depends(authenticate),idempotency_key:str|None=Header(default=None)):
        return case_ensure_common(request,alert_id,identity,idempotency_key,'refresh')
    @app.get(PREFIX+'/alerts/{alert_id}/case-link')
    def case(request:Request,alert_id:uuid.UUID,identity=Depends(authenticate)):
        facade=CaseSyncFacade(app.state.database,identity['sources'],getattr(settings,'case_base_url','') or '')
        return envelope(request,facade.link(alert_id))
    @app.get(PREFIX+'/entities')
    def entities(request:Request,source:list[str]=Query(...),from_time:datetime=Query(alias='from'),to:datetime=Query(...),limit:int=Query(200,ge=1,le=500),identity=Depends(authenticate)):
        return envelope(request,query(identity).entities(source,from_time,to,limit))
    @app.get(PREFIX+'/timeline')
    def timeline(request:Request,source:list[str]=Query(...),from_time:datetime=Query(alias='from'),to:datetime=Query(...),interval:str='minute',identity=Depends(authenticate)):
        return envelope(request,query(identity).timeline(source,from_time,to,interval))
    @app.post(PREFIX+'/graph/query')
    def graph(request:Request,body:GraphQuery,identity=Depends(authenticate)):
        result=query(identity).graph(body)
        with app.state.database.connect() as c:repo.audit(c,'graph.query_completed',identity['caller'],detail={'nodes':len(result['nodes']),'edges':len(result['edges']),'truncated':result['truncated']})
        return envelope(request,result)
    @app.get(PREFIX+'/skills')
    def skills(request:Request,identity=Depends(authenticate)):
        with app.state.database.connect() as c: rows=c.execute("SELECT skill_id,title,revision,source_url,retrieved_at,content_sha256,license,reviewer,reviewed_at,permissions,dependencies,adaptation,approval_state FROM soc.skills WHERE approval_state='approved' ORDER BY title").fetchall()
        return envelope(request,rows)
    @app.get(PREFIX+'/skills/{skill_id}')
    def skill(request:Request,skill_id:str,identity=Depends(authenticate)):
        with app.state.database.connect() as c: row=c.execute('SELECT skill_id,title,revision,source_url,retrieved_at,content_sha256,license,reviewer,reviewed_at,permissions,dependencies,adaptation,approval_state,content FROM soc.skills WHERE skill_id=%s',(skill_id,)).fetchone()
        if not row or row['approval_state']!='approved':raise HTTPException(404,'Skill not found')
        return envelope(request,row)
    @app.post(PREFIX+'/investigations',status_code=202)
    def investigate(request:Request,body:dict,identity=Depends(authenticate)):
        if not llm_configured(settings): raise HTTPException(503,'Model assistance disabled; approved LLM_* configuration is unavailable')
        required={'question','skill_id','skill_revision','sources','from','to'}
        if not required.issubset(body): raise HTTPException(422,'Investigation scope is incomplete')
        query(QueryFacade(app.state.database,identity['sources']).scope(body['sources'])) if False else None
        with app.state.database.connect() as c:
            skill=c.execute("SELECT * FROM soc.skills WHERE skill_id=%s AND revision=%s AND approval_state='approved'",(body['skill_id'],body['skill_revision'])).fetchone()
            if not skill:raise HTTPException(409,'Approved skill revision not found')
            run_id=uuid.uuid4()
            query_facade=QueryFacade(app.state.database,identity['sources']);query_facade.scope(body['sources'])
            start=datetime.fromisoformat(body['from'].replace('Z','+00:00'));end=datetime.fromisoformat(body['to'].replace('Z','+00:00'));query_facade.bounds(start,end)
            events,_=query_facade.events(body['sources'],start,end,limit=50)
            refs=[{'event_id':str(e['event_id']),'event_time':e['event_time']} for e in events]
            prompt=[{'role':'system','content':'You are a read-only defensive SOC assistant. Distinguish observed facts from hypotheses. Cite only event IDs supplied in the evidence.'},{'role':'user','content':f"Procedure: {skill['title']}@{skill['revision']}\nQuestion: {body['question']}\nEvidence: {json.dumps([normalize(e) for e in events],default=str)}"}]
            try:
                result=OpenAICompatibleClient(settings.llm_base_url,settings.llm_api_key,settings.llm_model,settings.llm_timeout_seconds,settings.llm_max_retries).complete(prompt)
            except LLMUnavailable as exc: raise HTTPException(503,str(exc))
            c.execute("INSERT INTO soc.investigations(run_id,skill_id,skill_revision,state,question,sources,from_time,to_time,claims,evidence_refs,tool_receipts,model_receipts) VALUES (%s,%s,%s,'succeeded',%s,%s,%s,%s,%s,%s,%s,%s)", (run_id,skill['skill_id'],skill['revision'],body['question'],Jsonb(body['sources']),start,end,Jsonb([{'text':result.content,'kind':'model_output','evidence_refs':refs}]),Jsonb(refs),Jsonb([{'tool':'events','count':len(events),'bounded':True}]),Jsonb({'model':result.model,'usage':result.usage})))
            investigation_id=c.execute('SELECT investigation_id FROM soc.investigations WHERE run_id=%s',(run_id,)).fetchone()['investigation_id']
        return envelope(request,{'run_id':str(run_id),'investigation_id':str(investigation_id),'state':'succeeded','evidence_refs':refs})
    @app.get(PREFIX+'/investigations/{run_id}')
    def investigation(request:Request,run_id:uuid.UUID,identity=Depends(authenticate)):
        with app.state.database.connect() as c: row=c.execute('SELECT * FROM soc.investigations WHERE run_id=%s',(run_id,)).fetchone()
        if not row:raise HTTPException(404,'Investigation not found')
        if not all(QueryFacade(None,identity['sources']).allowed(s) for s in row['sources']):raise HTTPException(404,'Investigation not found')
        return envelope(request,row)
    @app.post(PREFIX+'/actions')
    def action(request:Request,identity=Depends(authenticate)):raise HTTPException(403,'Response disabled pending independent authority verification')
    @app.get(PREFIX+'/tracecat/cases/{case_id}')
    def tracecat_case_proxy(request:Request,case_id:uuid.UUID,identity=Depends(authenticate)):
        """Return the bounded, persisted Tracecat projection for an authorized case."""
        require(identity,'operator')
        with app.state.database.connect() as c:
            row=c.execute('''SELECT d.case_id,d.projection,d.observed_at,d.state,a.source
                             FROM soc.tracecat_deliveries d JOIN soc.alerts a ON a.alert_id=d.alert_id
                             WHERE d.case_id=%s ORDER BY d.updated_at DESC LIMIT 1''',(str(case_id),)).fetchone()
        if not row or not allowed(identity,row['source']):
            raise HTTPException(404,'Case not found')
        projection=row['projection'] or {}
        analysis=projection.get('ai_analysis')
        return envelope(request,{
            'case_id':str(row['case_id']),
            'title':projection.get('title') or 'ThreatHunter investigation case',
            'ai_analysis':analysis if isinstance(analysis,dict) else None,
            'case_url':projection.get('case_url') or f'/cases/{row["case_id"]}',
            'status':row['state'],
            'updated_at':row['observed_at'],
        })

    if integration_router:app.include_router(integration_router)
    # Mount frontend static files as fallback (after all API routes)
    FRONTEND_DIST = Path(__file__).parents[1] / 'frontend' / 'dist'
    if FRONTEND_DIST.exists():
        app.mount("/", StaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
    return app

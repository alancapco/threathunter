"""Forward-only migration and separate least-privilege local identities.
Run: .venv/bin/python provision.py. Existing .env is never read or rewritten.
"""
import json, os, secrets, subprocess
from pathlib import Path
from urllib.parse import quote

ROOT=Path(__file__).resolve().parents[1]
CONFIG=ROOT/'backend'/'.runtime.json'

def sql(text):
    result=subprocess.run(['docker','exec','-i','threathunter-postgres-1','psql','-X','-q','-v','ON_ERROR_STOP=1','-U','soc_admin','-d','soc'],input=text,text=True,capture_output=True)
    if result.returncode:
        raise RuntimeError('Database provisioning failed; details withheld to protect credentials')

def main():
    if CONFIG.exists():
        print('Runtime configuration already exists; refusing to rotate credentials implicitly.')
        return
    api=secrets.token_urlsafe(36);worker=secrets.token_urlsafe(36);reader=secrets.token_urlsafe(36);authdb=secrets.token_urlsafe(36);actionapi=secrets.token_urlsafe(36)
    sql(f"""DO $$ BEGIN
    IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_auth') THEN CREATE ROLE th_auth LOGIN PASSWORD '{authdb}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; ELSE RAISE EXCEPTION 'Role already exists'; END IF;
    IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_action_fn') THEN CREATE ROLE th_action_fn NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; END IF;
    IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_action_api') THEN CREATE ROLE th_action_api LOGIN PASSWORD '{actionapi}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; ELSE RAISE EXCEPTION 'Role already exists'; END IF;
    IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_api') THEN CREATE ROLE th_api LOGIN PASSWORD '{api}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; ELSE RAISE EXCEPTION 'Role already exists'; END IF;
    IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_worker') THEN CREATE ROLE th_worker LOGIN PASSWORD '{worker}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; ELSE RAISE EXCEPTION 'Role already exists'; END IF;
    IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='th_query') THEN CREATE ROLE th_query LOGIN PASSWORD '{reader}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT; ELSE RAISE EXCEPTION 'Role already exists'; END IF;
    END $$;""")
    for migration in sorted((ROOT/'db/migrations').glob('*.sql')):
        sql(migration.read_text())
    sql(f"""REVOKE ALL ON SCHEMA soc FROM PUBLIC;
    GRANT USAGE ON SCHEMA soc TO th_api,th_worker,th_query,th_auth,th_action_fn;
    GRANT SELECT ON soc.events,soc.entities,soc.relations,soc.relation_evidence,soc.alerts,soc.alert_evidence,soc.scenario_runs,soc.jobs,soc.worker_status TO th_api;
    GRANT SELECT ON soc.events,soc.entities,soc.relations,soc.relation_evidence,soc.alerts,soc.alert_evidence,soc.scenario_runs TO th_query;
    GRANT INSERT ON soc.events,soc.ingest_keys,soc.jobs,soc.idempotency,soc.ingest_batches,soc.scenario_runs,soc.sessions,soc.audit,soc.reset_confirmations,soc.login_attempts TO th_api;
    GRANT UPDATE ON soc.ingest_keys,soc.sessions TO th_api;
    GRANT DELETE ON soc.sessions TO th_api;
    GRANT INSERT ON soc.events,soc.ingest_keys,soc.ingest_batches,soc.jobs,soc.entities,soc.relations,soc.relation_evidence,soc.alerts,soc.alert_evidence,soc.outbox,soc.audit,soc.worker_status,soc.tracecat_deliveries,soc.tracecat_receipts TO th_worker;
    GRANT UPDATE ON soc.ingest_keys,soc.jobs,soc.entities,soc.relations,soc.alerts,soc.outbox,soc.worker_status,soc.tracecat_deliveries,soc.scenario_runs TO th_worker;
    REVOKE ALL ON soc.action_identities,soc.action_sessions,soc.action_requests,soc.action_request_audit FROM th_api,th_worker,th_query,th_auth;
    GRANT EXECUTE ON FUNCTION soc.action_auth_lookup(text) TO th_auth;
    GRANT USAGE,SELECT ON SEQUENCE soc.audit_id_seq,soc.login_attempts_attempt_id_seq TO th_api;
    GRANT USAGE,SELECT ON SEQUENCE soc.audit_id_seq,soc.outbox_id_seq TO th_worker;
    ALTER ROLE th_api SET statement_timeout='5s'; ALTER ROLE th_worker SET statement_timeout='30s'; ALTER ROLE th_query SET statement_timeout='5s'; ALTER ROLE th_auth SET statement_timeout='5s';
    """)
    credentials={}
    for caller,role,sources in [('lab-intake','intake',['sandbox-app']),('lab-reader','reader',['sandbox-app','replay:*']),('lab-operator','operator',['sandbox-app','replay:*'])]:
        credentials[secrets.token_urlsafe(36)]={'caller':caller,'role':role,'sources':sources}
    data={'database_url':f'postgresql://th_api:{quote(api)}@127.0.0.1:55432/soc',
          'worker_database_url':f'postgresql://th_worker:{quote(worker)}@127.0.0.1:55432/soc',
          'p2_isolate_enabled':True,
          'action_auth_database_url':f'postgresql://th_auth:{quote(authdb)}@127.0.0.1:55432/soc',
          'action_database_url':f'postgresql://th_action_api:{quote(actionapi)}@127.0.0.1:55432/soc',
          'credentials':credentials,'operator':{'username':'operator','password':secrets.token_urlsafe(24),'sources':['sandbox-app','replay:*']}}
    fd=os.open(CONFIG,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as f: json.dump(data,f)
    query_file=ROOT/'backend'/'.query.json'
    fd=os.open(query_file,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as f: json.dump({'database_url':f'postgresql://th_query:{quote(reader)}@127.0.0.1:55432/soc'},f)
    print('Forward migration applied. Runtime roles created. Separate mode-0600 configuration written; no credentials displayed.')
if __name__=='__main__': main()

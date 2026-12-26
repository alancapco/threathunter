BEGIN;
CREATE TABLE IF NOT EXISTS soc.schema_migrations(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE soc.events ADD COLUMN IF NOT EXISTS schema_version text NOT NULL DEFAULT '1.0';
ALTER TABLE soc.events ADD COLUMN IF NOT EXISTS parser_version text NOT NULL DEFAULT 'legacy';
ALTER TABLE soc.events ADD COLUMN IF NOT EXISTS provenance jsonb NOT NULL DEFAULT '{"kind":"legacy_unknown"}';
ALTER TABLE soc.events ADD COLUMN IF NOT EXISTS original jsonb;
ALTER TABLE soc.events ADD COLUMN IF NOT EXISTS outcome text;
ALTER TABLE soc.events ADD COLUMN IF NOT EXISTS application_id text;
ALTER TABLE soc.events ADD COLUMN IF NOT EXISTS object_id text;
ALTER TABLE soc.ingest_keys ADD COLUMN IF NOT EXISTS fingerprint text;
ALTER TABLE soc.ingest_keys ADD COLUMN IF NOT EXISTS event_time timestamptz;
ALTER TABLE soc.ingest_keys ADD COLUMN IF NOT EXISTS event_id uuid;
CREATE INDEX IF NOT EXISTS events_source_principal_idx ON soc.events(source,principal_id,event_time);
CREATE INDEX IF NOT EXISTS events_source_session_idx ON soc.events(source,session_id,event_time);
CREATE TABLE IF NOT EXISTS soc.jobs (
 job_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), kind text NOT NULL, source text NOT NULL,
 payload jsonb NOT NULL, state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','succeeded','failed','blocked')),
 attempts int NOT NULL DEFAULT 0, available_at timestamptz NOT NULL DEFAULT now(), lease_owner text,
 lease_until timestamptz, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 result jsonb, error_code text, logical_key text UNIQUE);
CREATE INDEX IF NOT EXISTS jobs_claim_idx ON soc.jobs(state,available_at);
CREATE TABLE IF NOT EXISTS soc.worker_status(worker_id text PRIMARY KEY, observed_at timestamptz NOT NULL DEFAULT now(), state text NOT NULL);
CREATE TABLE IF NOT EXISTS soc.alerts (
 alert_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), source text NOT NULL, rule_id text NOT NULL, rule_version text NOT NULL,
 successful_login_event_time timestamptz NOT NULL, successful_login_event_id uuid NOT NULL,
 reason jsonb NOT NULL, provenance jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(rule_id,rule_version,source,successful_login_event_id),
 FOREIGN KEY(successful_login_event_time,successful_login_event_id) REFERENCES soc.events(event_time,event_id));
CREATE TABLE IF NOT EXISTS soc.alert_evidence(alert_id uuid NOT NULL REFERENCES soc.alerts, event_time timestamptz NOT NULL,event_id uuid NOT NULL,
 PRIMARY KEY(alert_id,event_time,event_id),FOREIGN KEY(event_time,event_id) REFERENCES soc.events(event_time,event_id));
ALTER TABLE soc.relations ADD COLUMN IF NOT EXISTS rule_id text;
ALTER TABLE soc.relations ADD COLUMN IF NOT EXISTS rule_version text;
ALTER TABLE soc.relations ADD COLUMN IF NOT EXISTS logical_key text;
CREATE UNIQUE INDEX IF NOT EXISTS relations_logical_key_idx ON soc.relations(logical_key);
ALTER TABLE soc.outbox ADD COLUMN IF NOT EXISTS logical_key text;
ALTER TABLE soc.outbox ADD COLUMN IF NOT EXISTS state text NOT NULL DEFAULT 'blocked';
ALTER TABLE soc.outbox ADD COLUMN IF NOT EXISTS available_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE soc.outbox ADD COLUMN IF NOT EXISTS lease_owner text;
ALTER TABLE soc.outbox ADD COLUMN IF NOT EXISTS lease_until timestamptz;
ALTER TABLE soc.outbox ADD COLUMN IF NOT EXISTS last_error text;
CREATE UNIQUE INDEX IF NOT EXISTS outbox_logical_key_idx ON soc.outbox(logical_key);
CREATE TABLE IF NOT EXISTS soc.idempotency(caller text NOT NULL,route text NOT NULL,key text NOT NULL,fingerprint text NOT NULL,response jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(caller,route,key));
CREATE TABLE IF NOT EXISTS soc.ingest_batches(batch_id uuid NOT NULL,caller text NOT NULL,receipt jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(batch_id,caller));
CREATE TABLE IF NOT EXISTS soc.scenario_runs(run_id uuid PRIMARY KEY,fixture_id text NOT NULL,fixture_version text NOT NULL,source text NOT NULL,seed int NOT NULL,
 job_id uuid REFERENCES soc.jobs,manifest jsonb NOT NULL,archived_at timestamptz,created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS soc.sessions(session_hash text PRIMARY KEY,caller text NOT NULL,role text NOT NULL,sources jsonb NOT NULL,csrf_hash text NOT NULL,expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS soc.audit(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,event_name text NOT NULL,caller text NOT NULL,source text,request_id text,
 detail jsonb NOT NULL DEFAULT '{}',created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS soc.tracecat_deliveries(delivery_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),alert_id uuid NOT NULL REFERENCES soc.alerts,
 external_key text NOT NULL UNIQUE,message_id uuid NOT NULL DEFAULT gen_random_uuid(),state text NOT NULL DEFAULT 'blocked',operation text NOT NULL DEFAULT 'ensure',
 attempt_id uuid,claim_owner text,claim_until timestamptz,create_permit_id uuid UNIQUE,create_permit_consumed_at timestamptz,
 case_id text UNIQUE,projection jsonb,callback_hash text,reason text NOT NULL DEFAULT 'integration_not_configured',
 observed_at timestamptz,created_at timestamptz NOT NULL DEFAULT now(),updated_at timestamptz NOT NULL DEFAULT now(),UNIQUE(alert_id));
CREATE TABLE IF NOT EXISTS soc.tracecat_receipts(receipt_id uuid PRIMARY KEY,delivery_id uuid NOT NULL REFERENCES soc.tracecat_deliveries,fingerprint text NOT NULL,receipt jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
INSERT INTO soc.schema_migrations(version) VALUES ('002_foundation') ON CONFLICT DO NOTHING;
COMMIT;

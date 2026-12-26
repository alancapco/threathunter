BEGIN;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS workflow_id text;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS workflow_revision text;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS workflow_execution_id text;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS dispatch_started_at timestamptz;
INSERT INTO soc.schema_migrations(version) VALUES ('003_tracecat_fences') ON CONFLICT DO NOTHING;
COMMIT;

BEGIN;
-- G5 case sync state machine (frozen spec v1.0). Actual table is soc.tracecat_deliveries.
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS last_attempt_at timestamptz;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS next_attempt_at timestamptz;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS error_code text;
ALTER TABLE soc.tracecat_deliveries ADD COLUMN IF NOT EXISTS error_detail text;
-- Non-secret workflow identity and trusted case URL base, keyed by source then wildcard '*'.
CREATE TABLE IF NOT EXISTS soc.tracecat_workflow_config(
  source text NOT NULL, operation text NOT NULL, workflow_id text NOT NULL,
  workflow_revision text NOT NULL, webhook_url text NOT NULL, case_base_url text,
  enabled boolean NOT NULL DEFAULT false, updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(source,operation));
DO $$ BEGIN
IF EXISTS(SELECT FROM pg_roles WHERE rolname='th_api') THEN
  GRANT INSERT ON soc.tracecat_deliveries TO th_api;
  GRANT SELECT ON soc.tracecat_workflow_config TO th_api;
END IF;
IF EXISTS(SELECT FROM pg_roles WHERE rolname='th_worker') THEN
  GRANT SELECT ON soc.tracecat_workflow_config TO th_worker;
END IF;
END $$;
INSERT INTO soc.schema_migrations(version) VALUES ('008_g5_case_sync') ON CONFLICT DO NOTHING;
COMMIT;

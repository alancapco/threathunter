BEGIN;
ALTER TABLE soc.action_requests ADD COLUMN IF NOT EXISTS execution_state text NOT NULL DEFAULT 'not_started' CHECK (execution_state IN ('not_started','running','executed','verified','recovered','unknown'));
ALTER TABLE soc.action_requests ADD COLUMN IF NOT EXISTS execution_receipt jsonb;
ALTER TABLE soc.action_requests ADD COLUMN IF NOT EXISTS executed_at timestamptz;
ALTER TABLE soc.action_requests ADD COLUMN IF NOT EXISTS verified_at timestamptz;
ALTER TABLE soc.action_requests ADD COLUMN IF NOT EXISTS recovered_at timestamptz;
INSERT INTO soc.schema_migrations(version) VALUES ('012_action_execution_state') ON CONFLICT DO NOTHING;
COMMIT;

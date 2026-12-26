BEGIN;
GRANT SELECT (execution_state,execution_receipt) ON soc.action_requests TO th_action_api;
INSERT INTO soc.schema_migrations(version) VALUES ('013_action_execution_read_grant') ON CONFLICT DO NOTHING;
COMMIT;

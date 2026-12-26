BEGIN;
-- The authenticated bridge is mounted in the API process and uses th_api.
-- Grant only the writes required by its durable claim and receipt endpoints.
DO $$ BEGIN
IF EXISTS(SELECT FROM pg_roles WHERE rolname='th_api') THEN
 GRANT UPDATE ON soc.tracecat_deliveries TO th_api;
 GRANT INSERT ON soc.tracecat_receipts TO th_api;
END IF;
END $$;
INSERT INTO soc.schema_migrations(version) VALUES ('007_tracecat_bridge_runtime_grants') ON CONFLICT DO NOTHING;
COMMIT;

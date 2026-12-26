BEGIN;
DO $$ BEGIN
IF EXISTS(SELECT FROM pg_roles WHERE rolname='th_worker') THEN GRANT INSERT ON soc.ingest_batches TO th_worker; END IF;
END $$;
INSERT INTO soc.schema_migrations(version) VALUES ('004_worker_manifest_grant') ON CONFLICT DO NOTHING;
COMMIT;
